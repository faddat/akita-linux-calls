# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the guest guard against an in-memory model of the lab."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
import unittest
from unittest.mock import patch


spec = spec_from_file_location(
    "hfp_guard", Path(__file__).resolve().parents[1] / "headset-lab/lab_guard.py"
)
guard = module_from_spec(spec)
spec.loader.exec_module(guard)

HF = "00:AA:01:01:00:42"
AG = "00:AA:01:00:00:42"
RELEASE = "6.12.1+deb13-arm64"
CMDLINE = "console=ttyAMA0 rdinit=/init mm.headset=1 loglevel=3 panic=0"
BUS = "unix:path=/run/dbus/system_bus_socket"


def guest(
    *,
    system="Linux",
    machine="aarch64",
    uid=0,
    compatible=b"linux,dummy-virt\0",
    command=CMDLINE,
    release=RELEASE,
    bus=BUS,
    runtime=True,
    network=("lo",),
    present=(),
    disks=("loop0", "ram1", "zram2", "mtdblock0"),
    readonly="1",
    pci=("0x060000",),
    controllers=("hci0", "hci1"),
    links=None,
    server=True,
):
    """Replace the guard's complete OS, platform and path dependencies."""
    files = {
        "/proc/device-tree/compatible": compatible,
        "/proc/cmdline": command + "\n",
        "/etc/hfp-release": release + "\n",
        "/sys/block/mtdblock0/ro": readonly + "\n",
    }
    classes = [f"/sys/bus/pci/devices/0000:00:{i:02x}.0/class" for i in range(len(pci))]
    files.update(zip(classes, pci))

    class VirtualPath(PurePosixPath):
        def read_bytes(self):
            return files[str(self)]

        def read_text(self):
            return files[str(self)]

        def is_dir(self):
            return str(self) == "/run/hfp" and runtime

        def is_socket(self):
            return str(self) == "/run/hfp/bt-server-bredrle" and server

        def iterdir(self):
            names = {"/sys/block": disks, "/sys/class/bluetooth": controllers}
            return (self / name for name in names[str(self)])

        def glob(self, pattern):
            assert str(self) == "/sys/bus/pci/devices" and pattern == "*/class"
            return map(VirtualPath, classes)

        def resolve(self, *, strict):
            assert strict and str(self.parent) == "/sys/class/bluetooth"
            path = (links or {}).get(
                self.name, f"/sys/devices/virtual/bluetooth/{self.name}"
            )
            if path is None:
                raise FileNotFoundError
            return VirtualPath(path)

    return patch.multiple(
        guard,
        Path=VirtualPath,
        platform=SimpleNamespace(
            system=lambda: system, machine=lambda: machine, release=lambda: RELEASE
        ),
        os=SimpleNamespace(
            geteuid=lambda: uid,
            environ={} if bus is None else {"DBUS_SYSTEM_BUS_ADDRESS": bus},
            listdir=lambda path: {"/sys/class/net": list(network)}[path],
            path=SimpleNamespace(lexists=present.__contains__),
        ),
    )


class GuardTests(unittest.TestCase):
    def reject_guest(self, **changes):
        with self.subTest(changes=changes), guest(**changes):
            with self.assertRaises(OSError):
                guard.in_guest()
            # The headset independently revalidates isolation before opening sockets.
            with self.assertRaises(OSError):
                guard.isolated_pair(HF, AG)

    def test_guest_before_and_after_attachment(self):
        with guest(controllers=()):
            self.assertIs(guard.in_guest(), True)
            with self.assertRaises(OSError):
                guard.isolated_pair(HF, AG)
        with guest(controllers=("hci1", "hci0", "hci0:256")):
            self.assertIs(guard.isolated_pair(HF, AG), True)

    def test_exact_guest_identity(self):
        self.reject_guest(system="Darwin")
        self.reject_guest(machine="x86_64")
        self.reject_guest(uid=1000)
        self.reject_guest(compatible=b"google,zuma-akita\0")
        self.reject_guest(compatible=b"linux,dummy-virt\0another,board\0")
        self.reject_guest(command=CMDLINE.replace("mm.headset=1", "mm.headset=0"))
        self.reject_guest(command=CMDLINE + " extra=1")
        self.reject_guest(release=RELEASE + "-different")
        self.reject_guest(runtime=False)
        self.reject_guest(bus=None)
        self.reject_guest(bus="unix:path=/tmp/unexpected")

    def test_no_network_radio_sound_or_writable_disks(self):
        for network in ((), ("eth0",), ("lo", "eth0"), ("lo", "wlan0"), ("lo", "usb0")):
            self.reject_guest(network=network)
        for path in ("/sys/class/ieee80211", "/dev/snd"):
            self.reject_guest(present=(path,))
        for disk in ("sda", "vda", "nvme0n1", "mtdblock1", "loop0p1", "ram"):
            self.reject_guest(disks=("loop0", disk))
        self.reject_guest(readonly="0")

    def test_disallowed_pci_classes(self):
        for device in ("0x010802", "0x020000", "0x040300", "0x0c0330", "0x0d1100"):
            self.reject_guest(pci=("0x060000", device))

    def test_only_expected_virtual_controllers_and_server(self):
        for names in (("hci0",), ("hci1", "hci2"), ("hci0", "hci1", "hci2")):
            with (
                self.subTest(names=names),
                guest(controllers=names),
                self.assertRaises(OSError),
            ):
                guard.isolated_pair(HF, AG)
        for name in ("hci0", "hci1"):
            for target in (
                None,
                f"/sys/devices/platform/uart/bluetooth/{name}",
                f"/sys/devices/virtual-other/bluetooth/{name}",
                "/sys/devices/virtual/bluetooth/hci2",
            ):
                with (
                    self.subTest(name=name, target=target),
                    guest(links={name: target}),
                ):
                    with self.assertRaises(OSError):
                        guard.isolated_pair(HF, AG)
        with guest(server=False), self.assertRaises(OSError):
            guard.isolated_pair(HF, AG)

    def test_addresses_are_ordered_and_exact(self):
        for hf, ag in (
            (AG, HF),
            (AG, AG),
            (HF, HF),
            ("", AG),
            (None, AG),
            (HF.lower(), AG),
            (HF, AG + " "),
            ("00:AA:01:02:00:42", AG),
        ):
            with self.subTest(hf=hf, ag=ag), guest(), self.assertRaises(OSError):
                guard.isolated_pair(hf, ag)


if __name__ == "__main__":
    unittest.main()
