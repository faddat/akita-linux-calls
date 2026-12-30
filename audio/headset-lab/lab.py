# SPDX-License-Identifier: GPL-2.0-only
"""Guest-only HFP integration. Run by /init, never by a developer shell."""
from contextlib import ExitStack
from pathlib import Path
import subprocess
import sys
import time


def checkpoint(label):
    print("HF:", label, flush=True)


def stop(service):
    if service.poll() is None:
        service.terminate()
    try:
        service.wait(timeout=1)
    except subprocess.TimeoutExpired:
        service.kill()
        service.wait()


def experiment(stack):
    from lab_guard import AG, HF, require, isolated_pair, in_guest
    require(in_guest() is True and not any(Path("/sys/class/bluetooth").iterdir()))

    import dbus
    import dbus.service
    from dbus.mainloop.glib import DBusGMainLoop
    from gi.repository import GLib
    from controllers import Controllers
    from headset import Headset
    import blue_audio
    from iroh_call import exercise

    DBusGMainLoop(set_as_default=True)
    context = GLib.MainContext.default()
    services = []
    links = None

    def launch(*args):
        child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
        stack.callback(stop, child)
        services.append(child)

    def wait(test, timeout=8):
        limit = time.monotonic() + timeout
        while time.monotonic() < limit:
            require(all(service.poll() is None for service in services))
            if links is not None:
                links.check()
            for _ in range(32):
                if not context.iteration(False):
                    break
            if test():
                return
            time.sleep(.01)
        raise TimeoutError

    launch("/bin/dbus-daemon", "--config-file=/etc/bus.conf", "--nofork", "--nopidfile", "--nosyslog")
    launch("/bin/btvirt", "-s/run/hfp")
    server = Path("/run/hfp/bt-server-bredrle")
    wait(lambda: server.is_socket() and Path("/run/dbus/system_bus_socket").is_socket())
    bus = dbus.SystemBus(private=True)
    stack.callback(bus.close)
    links = stack.enter_context(Controllers(server))
    for index, slave in enumerate(links.slaves):
        require(Path(slave).parent == Path("/dev/pts") and Path(slave).name.isdecimal())
        launch("/bin/btattach", "-B", slave, "-P", "h4", "-S", "3000000", "-N")
        wait(lambda: Path(f"/sys/class/bluetooth/hci{index}").is_dir())
    isolated_pair(HF, AG)
    checkpoint("controllers")

    bluez = "org.bluez"
    adapter = "org.bluez.Adapter1"
    device = "org.bluez.Device1"
    agent = "org.bluez.Agent1"
    manager = "org.freedesktop.DBus.ObjectManager"
    properties = "org.freedesktop.DBus.Properties"
    adapters = {"/org/bluez/hci0": AG, "/org/bluez/hci1": HF}
    ag, hf = adapters
    gateway = hf + "/dev_" + AG.replace(":", "_")
    headset = ag + "/dev_" + HF.replace(":", "_")

    def iface(path, name):
        return dbus.Interface(bus.get_object(bluez, path, introspect=False), name)

    def objects():
        return iface("/", manager).GetManagedObjects(timeout=1)

    def enable(path, interface, name):
        iface(path, properties).Set(interface, name, dbus.Boolean(True, variant_level=1), timeout=2)

    class PairAgent(dbus.service.Object):
        @staticmethod
        def validate(path):
            isolated_pair(HF, AG)
            require(path in (gateway, headset))

        @dbus.service.method(agent, in_signature="ou", out_signature="")
        def RequestConfirmation(self, path, number):
            self.validate(path)

        @dbus.service.method(agent, in_signature="o", out_signature="")
        def RequestAuthorization(self, path):
            self.validate(path)

        @dbus.service.method(agent, in_signature="os", out_signature="")
        def AuthorizeService(self, path, uuid):
            self.validate(path)
            require(uuid.lower() in ("0000111e-0000-1000-8000-00805f9b34fb",
                                     "0000111f-0000-1000-8000-00805f9b34fb"))

        @dbus.service.method(agent, in_signature="", out_signature="")
        def Cancel(self):
            pass

        @dbus.service.method(agent, in_signature="", out_signature="")
        def Release(self):
            pass

    launch("/bin/bluetoothd", "--nodetach", "--configfile=/etc/main.conf")
    wait(lambda: bus.name_has_owner(bluez))
    wait(lambda: {path: info[adapter]["Address"] for path, info in objects().items()
                  if adapter in info} == adapters)
    pairing = PairAgent(bus, "/headset")
    registrar = iface("/org/bluez", "org.bluez.AgentManager1")
    registrar.RegisterAgent(pairing, "NoInputNoOutput", signature="os", timeout=2)
    registrar.RequestDefaultAgent(pairing, signature="o", timeout=2)
    for path in adapters:
        enable(path, adapter, "Powered")
        enable(path, adapter, "Pairable")
    enable(ag, adapter, "Discoverable")
    checkpoint("powered")
    discovery = iface(hf, adapter)
    discovery.SetDiscoveryFilter(dbus.Dictionary({"Transport": "bredr"}, signature="sv"), timeout=2)
    discovery.StartDiscovery(timeout=2)
    wait(lambda: gateway in objects(), timeout=16)
    discovery.StopDiscovery(timeout=2)
    require(objects()[gateway][device]["Address"] == AG)
    results = []
    iface(gateway, device).Pair(reply_handler=lambda: results.append(True),
                                error_handler=lambda error: results.append(False), timeout=20)
    wait(lambda: results, timeout=21)
    require(results == [True])
    wait(lambda: all(objects().get(d, {}).get(device, {}).get("Paired") for d in (gateway, headset)))
    for path, address in ((gateway, AG), (headset, HF)):
        require(objects()[path][device]["Address"] == address)
        enable(path, device, "Trusted")
    checkpoint("paired")
    launch("/bin/bluealsa", "-i", "hci0", "-p", "hfp-ag", "--codec=-mSBC", "--codec=-LC3-SWB")
    # Getting a bus name precedes BlueZ's RFCOMM listener. Wait for the
    # local service record on the actual virtual gateway before dialing.
    profile = "0000111f-0000-1000-8000-00805f9b34fb"
    wait(lambda: bus.name_has_owner("org.bluealsa") and profile in objects()[ag][adapter]["UUIDs"])
    with Headset(HF, AG) as handsfree:
        checkpoint("connected")
        exercise(blue_audio.Headset(HF, AG), handsfree, "/bin/mm-chat", checkpoint)
        handsfree.check()
        links.check()
        for stats in links.stats():
            require(all(stats[field] > 0 for field in ("tx_cmd", "rx_event", "tx_acl", "rx_acl")))
            require(stats["tx_sco"] >= 100 and stats["rx_sco"] >= 100)
        wait(lambda: True)
        checkpoint("streams")


if __name__ == "__main__":
    sys.path[:0] = ["/opt", "/usr/lib/python3/dist-packages"]
    try:
        with ExitStack() as stack:
            experiment(stack)
    except Exception:
        sys.exit(1)
