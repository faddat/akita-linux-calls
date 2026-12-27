#!/usr/bin/env python3
"""Offline regression for the pinned MMD → SITD → sit-sim chain. No live mode."""

import json
import os
import socket
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path

WORK = Path("/work")
ADDRESS = "unix:path=/work/bus"
SITD = "/src/packages/omamobile-modem-sit/bin/omamobile-sitd"
SIM = "/src/tools/sit-sim"
# Fictional caller from sit-sim and destination from MMD test/test_chain.py.
CALLER = "+12025550123"
OTHER = "+12025550199"


def isolated():
    if sys.platform != "linux" or os.getpid() != 1 or len(sys.argv) != 1:
        return False
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    uid_map = Path("/proc/self/uid_map").read_text().split()
    return (
        sys.argv[0] == "/check_voice.py"
        and sys.flags.isolated and not sys.flags.optimize
        and len(uid_map) == 3 and uid_map[0] == "0" and uid_map[1] != "0" and uid_map[2] == "1"
        and int(status["NoNewPrivs"]) == 1
        and int(status["CapBnd"], 16) == int(status["CapEff"], 16) == 0
        and socket.if_nameindex() == [(1, "lo")]
        and {p.name for p in Path("/dev").iterdir()} == {"null", "urandom"}
        and all(not any(Path(d).iterdir()) for d in ("/sys", "/run", WORK))
        and all(os.environ.get(k) == ADDRESS for k in ("DBUS_SYSTEM_BUS_ADDRESS", "DBUS_SESSION_BUS_ADDRESS"))
    )


if __name__ != "__main__" or not isolated():
    raise SystemExit("Requires run-private.sh with fresh isolated Linux namespaces")

sys.path.insert(0, "/src/packages/omamobile-mmd/test")
import env  # noqa: E402
import mm_api as mm  # noqa: E402


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def status():
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(3)
        sock.connect("run/socket")
        sock.sendall(b'{"action":"status"}\n')
        with sock.makefile("rb") as reader:
            response = json.loads(reader.readline(65536))
    assert response["ok"] and not response["result"]["audio"]["running"]
    return response["result"]


def install_fixture_extension():
    """After all stock checks, change only the chroot's throwaway source copies."""
    def replace_once(path, before, after):
        source = path.read_text()
        assert source.count(before) == 1
        path.write_text(source.replace(before, after))

    # Inject a synthetic IMS feature change, without an SMS or a call.
    replace_once(Path(SIM), "        elif command == 'sms':", """\
        elif command in ('fixture-sms-only', 'fixture-voice-sms'):
            features = 2 if command == 'fixture-sms-only' else 3
            self.indicate(0x0d05, struct.pack('<BBIHHH', 2, features, 3, 0, 0, 0))
        elif command == 'sms':""")
    # Private demonstration only. XFixtureVoiceReady is not a standard MM property.
    lib = Path("/src/packages/omamobile-mmd/lib")
    replace_once(lib / "mm_api.py", "properties={'Calls': 'ao', 'EmergencyOnly': 'b'}",
                 "properties={'Calls': 'ao', 'EmergencyOnly': 'b', 'XFixtureVoiceReady': 'b'}")
    replace_once(lib / "bridge.py", "EmergencyOnly=d['emergency_only'])",
                 "EmergencyOnly=d['emergency_only'],\n"
                 "                        XFixtureVoiceReady=self.status.get('modem', {}).get('voice') is True)")


class Fixture:
    def __init__(self, bus, stack, case):
        self.case = case
        directory = WORK / case
        directory.mkdir(mode=0o700)
        os.chdir(directory)
        stack.callback(os.chdir, WORK)
        Path("ril.conf").write_text(
            "[network]\napn = internet.example\nsim_timeout = 15\nregister_timeout = 15\n"
            "ims_timeout = 3\n[audio]\ncard = none\n[control]\nfollow_screen = no\n"
        )
        options = {"normal": [], "unconfirmed": ["--unconfirmed-hangup"],
                   "no-ims": ["--no-ims-registration"], "demo": ["--no-ims-registration"]}[case]
        self.sim = subprocess.Popen(
            [sys.executable, "-IB", SIM, "--ipc", "ipc0", "--router", "router",
             "--control", "control", "--transcript", "trace", *options],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        stack.callback(stop, self.sim)
        env.wait_until(lambda: all(Path(n).is_socket() for n in ("ipc0", "router", "control")), 5)
        log = stack.enter_context(open("sitd.log", "w"))
        self.sitd = subprocess.Popen(
            [sys.executable, "-IB", SITD, "--bringup"], stdout=log, stderr=subprocess.STDOUT,
            env=dict(os.environ, OMAMOBILE_SIT_RUN="run", OMAMOBILE_SIT_STATE="state",
                     OMAMOBILE_SIT_CONFIG="ril.conf", OMAMOBILE_SIT_DEFAULTS="/empty",
                     OMAMOBILE_SIT_DEVICE="unix:ipc0", OMAMOBILE_SIT_ROUTER="unix:router",
                     OMAMOBILE_SIT_BOOT="none"),
        )
        stack.callback(stop, self.sitd)
        env.wait_until(lambda: Path("run/socket").is_socket() or self.sitd.poll() is not None, 45)
        assert self.sitd.poll() is None
        self.mmd = env.Mmd(bus, "run/socket", str(directory))
        stack.callback(self.mmd.stop)
        self.client = env.Client(bus.connection)
        objects = env.wait_until(self.client.objects)
        self.modem, = [p for p, ifaces in objects.items() if mm.VOICE in ifaces]
        registered = case in ("normal", "unconfirmed")
        self.readiness(voice=registered, sms=registered)

    def readiness(self, *, voice, sms):
        # Check both published views before creating or answering any call.
        public = json.loads(Path("run/state.json").read_text())
        for modem in (public["modem"], status()["modem"]):
            assert modem["stage"] == "running" and modem["data"] is True
            assert modem["radio"] == "on" and modem["sim"]["state"] == "ready"
            assert modem["state"] == "registered" and modem["registration"] == "home"
            assert modem["voice"] is voice and modem["ready"] is voice
            assert modem["sms"] is sms
            assert modem["ims"] == ("registered" if voice or sms else "failed")
        assert self.client.prop(self.modem, mm.MODEM, "State") == mm.STATE_CONNECTED
        assert self.client.prop(self.modem, mm.MODEM_3GPP, "RegistrationState") == mm.REG_HOME
        expected = {"Calls": [], "EmergencyOnly": False}
        if self.case == "demo":
            expected["XFixtureVoiceReady"] = voice
        assert self.client.props(self.modem, mm.VOICE) == expected

    def control(self, command):
        if self.case == "demo":
            assert command in (b"fixture-sms-only", b"fixture-voice-sms")
        else:
            assert command in (b"ring", b"remote-hangup")
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.sendto(command, "control")

    def calls(self):
        paths = self.client.call(self.modem, mm.VOICE, "ListCalls")[0]
        assert self.client.prop(self.modem, mm.VOICE, "Calls") == paths
        return paths

    def check_call(self, path, state, reason, incoming):
        env.wait_until(lambda: self.client.prop(path, mm.CALL, "State") == state)
        props = self.client.props(path, mm.CALL)
        assert (props["State"], props["StateReason"]) == (state, reason)
        assert props["Direction"] == (mm.DIRECTION_INCOMING if incoming else mm.DIRECTION_OUTGOING)
        assert props["Number"] == (CALLER if incoming else OTHER)
        assert self.calls() == [path]

    def check_ril(self, state, incoming):
        call, = status()["calls"]
        assert call["state"] == state
        assert call["direction"] == ("incoming" if incoming else "outgoing")
        assert call["number"] == (CALLER if incoming else OTHER)
        public = json.loads(Path("run/state.json").read_text())
        assert public["calls"] == [dict(state=state, direction=call["direction"])]
        live = json.loads(Path("run/active.json").read_text())
        if state == "terminated":
            assert not live
        else:
            assert [record["id"] for record in live] == [call["id"]]

    def rejected(self, path, method, error="WrongState"):
        try:
            self.client.call(path, mm.CALL, method)
        except env.GLib.Error as exc:
            assert env.Gio.DBusError.get_remote_error(exc) == mm.ERROR_PREFIX + error
        else:
            raise AssertionError("invalid action accepted")

    def create(self):
        assert self.calls() == [] and not status()["calls"]
        path, = self.client.call(self.modem, mm.VOICE, "CreateCall", "a{sv}",
                                 ({"number": env.GLib.Variant("s", OTHER)},))
        self.check_call(path, mm.CALL_UNKNOWN, mm.REASON_UNKNOWN, False)
        assert not status()["calls"]  # CreateCall alone never dials
        return path

    def ring(self):
        assert self.calls() == [] and not status()["calls"]
        before = len(self.client.named("CallAdded"))
        self.control(b"ring")
        env.wait_until(lambda: len(self.client.named("CallAdded")) > before)
        path = self.client.named("CallAdded")[-1][3][0]
        self.check_call(path, mm.CALL_RINGING_IN, mm.REASON_INCOMING_NEW, True)
        self.check_ril("ringing-in", True)
        return path

    def changes(self, path):
        return [args for p, iface, _, args in self.client.named("StateChanged")
                if p == path and iface == mm.CALL]

    def delete(self, path):
        self.client.call(self.modem, mm.VOICE, "DeleteCall", "o", (path,))
        env.wait_until(lambda: not status()["calls"])
        assert not self.calls()
        for event in ("CallAdded", "CallDeleted"):
            assert [args for p, iface, _, args in self.client.named(event)
                    if p == self.modem and iface == mm.VOICE and args == (path,)] == [(path,)]
        try:
            self.client.props(path, mm.CALL)
        except env.GLib.Error as exc:
            assert env.Gio.DBusError.get_remote_error(exc) in (
                "org.freedesktop.DBus.Error.UnknownMethod", "org.freedesktop.DBus.Error.UnknownObject"
            )
        else:
            raise AssertionError("deleted Call still exported")

    def completed(self, incoming=False, answer=False, remote=False):
        path = self.ring() if incoming else self.create()
        previous = mm.CALL_RINGING_IN if incoming else mm.CALL_DIALING
        expected = []
        if not incoming:
            self.client.call(path, mm.CALL, "Start")
            expected.append((mm.CALL_UNKNOWN, mm.CALL_DIALING, mm.REASON_OUTGOING_STARTED))
        elif answer:
            self.client.call(path, mm.CALL, "Accept")
        if not incoming or answer:
            self.check_call(path, mm.CALL_ACTIVE, mm.REASON_ACCEPTED, incoming)
            self.check_ril("active", incoming)
            expected.append((previous, mm.CALL_ACTIVE, mm.REASON_ACCEPTED))
            previous = mm.CALL_ACTIVE
            self.rejected(path, "Accept" if incoming else "Start")
        if remote:
            self.control(b"remote-hangup")
        else:
            self.client.call(path, mm.CALL, "Hangup")
        self.check_call(path, mm.CALL_TERMINATED, mm.REASON_TERMINATED, incoming)
        self.check_ril("terminated", incoming)
        expected.append((previous, mm.CALL_TERMINATED, mm.REASON_TERMINATED))
        self.rejected(path, "Hangup")
        self.delete(path)
        assert self.changes(path) == expected

    def no_ims(self):
        # A connected data bearer does not establish voice readiness.
        # Exercise the pinned refusal path even though the pre-check failed.
        path = self.create()
        self.rejected(path, "Start")
        self.check_call(path, mm.CALL_TERMINATED, mm.REASON_ERROR, False)
        assert not status()["calls"]
        self.delete(path)

    def feature_changes(self):
        def changes():
            return [args[1]["XFixtureVoiceReady"]
                    for path, _, _, args in self.client.named("PropertiesChanged")
                    if path == self.modem and args[0] == mm.VOICE and "XFixtureVoiceReady" in args[1]]

        self.control(b"fixture-sms-only")
        env.wait_until(lambda: status()["modem"]["sms"])
        self.readiness(voice=False, sms=True)
        assert not changes()
        self.control(b"fixture-voice-sms")
        env.wait_until(lambda: changes() == [True])
        self.readiness(voice=True, sms=True)
        self.control(b"fixture-sms-only")
        env.wait_until(lambda: changes() == [True, False])
        self.readiness(voice=False, sms=True)

    def unconfirmed(self):
        path = self.ring()
        self.client.call(path, mm.CALL, "Accept")
        self.check_call(path, mm.CALL_ACTIVE, mm.REASON_ACCEPTED, True)
        self.client.call(path, mm.CALL, "Hangup")
        self.rejected(path, "Hangup", "InProgress")
        self.check_call(path, mm.CALL_ACTIVE, mm.REASON_ACCEPTED, True)
        self.check_ril("active", True)
        assert self.sitd.wait(timeout=25) != 0
        env.wait_until(lambda: not self.client.objects())
        assert self.sim.poll() is None and self.mmd.proc.poll() is None
        assert "hangup deadline expired" in Path("sitd.log").read_text()
        assert not Path("run/socket").exists() and not Path("run/state.json").exists()
        assert json.loads(Path("run/active.json").read_text())
        assert self.changes(path) == [(mm.CALL_RINGING_IN, mm.CALL_ACTIVE, mm.REASON_ACCEPTED)]

    def finish(self, expected):
        assert self.mmd.stop() == 0
        stop(self.sitd)
        stop(self.sim)
        assert not Path("run/socket").exists()
        if self.case != "unconfirmed":
            assert self.sitd.returncode == 0
        trace = [json.loads(line) for line in Path("trace").read_text().splitlines()]
        assert not any("violation" in e or e.get("event") == "send_sms" for e in trace)
        methods = {0x0D00: "dial", 0x0D02: "answer", 0x0D03: "hangup", 0x0D0A: "dtmf"}
        actions = []
        for entry in trace:
            if entry.get("event") == "control":
                actions.append(entry["command"])
            elif entry.get("type") == "req" and entry["id"] in methods:
                actions.append(methods[entry["id"]])
        assert actions == expected
        for log in ("sitd.log", "mmd.log"):
            assert "2025550" not in Path(log).read_text()


def main():
    os.chdir(WORK)
    with ExitStack() as cleanup:
        bus = env.PrivateBus(str(WORK))
        bus.address = ADDRESS
        cleanup.callback(bus.close)
        with ExitStack() as stack:
            fixture = Fixture(bus, stack, "normal")
            fixture.completed()
            fixture.completed(incoming=True, answer=True, remote=True)
            fixture.completed(incoming=True)
            fixture.completed(incoming=True, answer=True)
            fixture.finish(["dial", "hangup", "ring", "answer", "remote-hangup",
                            "ring", "hangup", "ring", "answer", "hangup"])
        print("PASS outgoing, answer + remote end, decline, answer + local end, deletion", flush=True)
        with ExitStack() as stack:
            fixture = Fixture(bus, stack, "no-ims")
            fixture.no_ims()
            fixture.finish([])
        print("PASS simulated data connected without IMS, voice start rejected", flush=True)
        with ExitStack() as stack:
            fixture = Fixture(bus, stack, "unconfirmed")
            fixture.unconfirmed()
            fixture.finish(["ring", "answer", "hangup"])
        print("PASS unconfirmed release, no retry, SITD stopped, MMD modem withdrawn", flush=True)
        install_fixture_extension()
        with ExitStack() as stack:
            fixture = Fixture(bus, stack, "demo")
            fixture.feature_changes()
            fixture.finish(["fixture-sms-only", "fixture-voice-sms", "fixture-sms-only"])
        print("PASS modified fixture only, D-Bus voice ready false → true → false, no calls", flush=True)


try:
    main()
except Exception as error:
    # Do not echo arguments, GLib messages, numbers, command transcripts or logs.
    tb = error.__traceback__
    while tb.tb_next and tb.tb_next.tb_frame.f_code.co_filename == __file__:
        tb = tb.tb_next
    print(f"FAIL {type(error).__name__} in {tb.tb_frame.f_code.co_name} line {tb.tb_lineno}", file=sys.stderr)
    raise SystemExit(1) from None
