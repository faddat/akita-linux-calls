# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic offline fixtures only. Never chroot or invoke a guest program."""
from contextlib import ExitStack
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
import os
from pathlib import Path
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import call, Mock, patch


WLAN = Path(__file__).resolve().parents[1] / "compact/wlan"
spec = spec_from_file_location("compact_wlan_staging", WLAN / "staging.py")
stage = module_from_spec(spec)
spec.loader.exec_module(stage)


def put(path, data, mode=0o644):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(data)
    path.chmod(mode)


def manifest(files):
    return b"".join((sha256(files[name]).hexdigest() + "  " + name + "\n").encode("ascii")
                    for name in sorted(files))


def leaves(root):
    return {str(path.relative_to(root)): os.readlink(path) if path.is_symlink()
            else stat.S_IMODE(path.stat().st_mode)
            for path in root.rglob("*") if path.is_symlink() or not path.is_dir()}


def dirs(root):
    return {str(p.relative_to(root)) for p in root.rglob("*") if not p.is_symlink() and p.is_dir()}


class InventoryTests(unittest.TestCase):
    def test_closed_inventory(self):
        base = set(stage.SELECT["manifest"]()) | {"usr/local/lib/akita/compact", "."}
        files = stage.additions()
        new = stage.directories()
        self.assertEqual((len(files), len(new)), (60, 24))
        self.assertFalse((files.keys() | new) & base)
        self.assertFalse(files.keys() & new)
        self.assertEqual(new, {str(p) for f in files for p in Path(f).parents} - base)
        self.assertEqual({f for f in files if f.endswith(".ko")},
                         {stage.MODULES + "/kernel/" + d for d in stage.DRIVERS})
        self.assertEqual({Path(f).name for f in files if f.endswith(".ko")}, {
            "phy-zuma-pcie.ko", "pcie-gs201.ko", "brcmutil.ko", "brcmfmac.ko",
            "brcmfmac-wcc.ko", "rfkill.ko", "cfg80211.ko",
        })
        self.assertEqual({f for f in files if "/firmware/" in f},
                         {stage.FW_DIR + "/" + name for name in stage.FW_NAMES} | {stage.MANIFEST})
        self.assertEqual({f for f in files if "/NetworkManager/" in f},
                         {"usr/lib/NetworkManager/1.46.0-2/libnm-device-plugin-wifi.so"})
        self.assertEqual({f for f in files if ".wants/" in f},
                         {"etc/systemd/system/sockets.target.wants/akita-wlan.socket"})
        self.assertFalse(any(f.startswith(("etc/NetworkManager/", "usr/share/dbus-1/system-services/"))
                             or f.endswith(".hcd") or "bluetooth" in f or "wwan" in f for f in files))

    def test_masks_controller_and_permissions(self):
        files = stage.additions()
        for name in ("etc/systemd/system/systemd-rfkill.service", "etc/systemd/system/systemd-rfkill.socket",
                     "etc/systemd/user/org.gnome.SettingsDaemon.Rfkill.service",
                     "etc/systemd/user/app-org.gnome.SettingsDaemon.Rfkill@autostart.service"):
            self.assertEqual(files[name], "/dev/null")
        self.assertEqual(files["etc/systemd/system/sockets.target.wants/akita-wlan.socket"],
                         "../akita-wlan.socket")
        sources = stage.references()
        self.assertEqual(sources[stage.LIB + "/akita_wifi.py"], WLAN.parents[2] / "wifi/mobile/akita_wifi.py")
        for name in ("panel.py", "control.py", "client.py", "org.manjaro.MobileWifi.svg"):
            self.assertEqual(sources[stage.LIB + "/" + name], WLAN / name)
        self.assertEqual(sources["usr/share/applications/" + stage.DESKTOP], WLAN / stage.DESKTOP)
        self.assertEqual(set(stage.MODPROBE.splitlines()), {b"options rfkill default_state=0",
                         b"blacklist cfg80211", b"blacklist rfkill", b"blacklist brcmutil"})
        rule = sources["usr/share/polkit-1/rules.d/00-akita-wlan.rules"].decode("ascii")
        self.assertIn('subject.user === "handset" && subject.active && subject.local', rule)
        self.assertIn("return polkit.Result.NO", rule)
        self.assertEqual({s for s in rule.split('"') if s.startswith("org.freedesktop.NetworkManager.")},
                         {"org.freedesktop.NetworkManager." + suffix
                          for suffix in ("", "settings.modify.own", "network-control", "wifi.scan")})

    def test_udev_supplies_pci_path_and_preserves_optional_usb_gadget(self):
        self.assertTrue({"usr/lib/udev/rules.d/75-net-description.rules",
                         "usr/lib/udev/rules.d/80-net-setup-link.rules",
                         "usr/lib/systemd/network/99-default.link"} <= set(stage.DATA))
        self.assertEqual(stage.references()["usr/lib/systemd/network/10-akita-usb.link"],
                         b"[Match]\nOriginalName=usb0\n\n[Link]\nNamePolicy=keep kernel\nMACAddressPolicy=none\n")


class StageTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.parent = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.source, self.root, self.wifi, self.db = (
            self.parent / n for n in ("source", "compact", "wifi", "regdb"))
        self.guest = SimpleNamespace(**vars(os))
        self.guest.geteuid = lambda: 0
        self.guest.uname = lambda: SimpleNamespace(sysname="Linux", machine="aarch64")
        stack.enter_context(patch.object(stage, "os", self.guest))
        self.run = Mock()
        stack.enter_context(patch.object(stage, "subprocess",
                                         SimpleNamespace(run=self.run, DEVNULL=subprocess.DEVNULL)))
        # Keep the host file permissions, simulating only ownership in this fixture.
        original_stat = Path.stat

        def root_owned(path, *args, **kwargs):
            actual = original_stat(path, *args, **kwargs)
            if path == self.parent or self.parent in path.parents:
                return os.stat_result((*actual[:4], 0, 0, *actual[6:]))
            return actual

        stack.enter_context(patch.object(Path, "stat", root_owned))
        files = stage.additions()
        for p in {str(p) for f in files for p in Path(f).parents} - stage.directories():
            (self.root / p).mkdir(parents=True, exist_ok=True)
            # Model the base image even when the test host uses umask 0002.
            (self.root / p).chmod(0o755)
        put(self.root / "etc/akita-compact-mode", b"akita\n", 0o444)
        put(self.root / "etc/passwd", b"root:x:0:0::/root:/bin/sh\nhandset:x:1000:1000::/home/handset:/bin/sh\n")
        put(self.root / "etc/group", b"root:x:0:\nhandset:x:1000:\n")
        put(self.root / "etc/modprobe.d/akita-lab.conf", b"blacklist pcie_gs201\nblacklist phy_zuma_pcie\n"
            b"blacklist brcmfmac\nblacklist hci_uart\nblacklist btbcm\n")
        put(self.root / "etc/resolv.conf", b"")
        for name in stage.SELECT["MASKS"]:
            (self.root / name).symlink_to("/dev/null")
        self.packages = {}
        for name, version in (("networkmanager", "1.46.0-2"), ("wpa_supplicant", "2:2.10-8")):
            path = self.source / f"var/lib/pacman/local/{name}-{version}/desc"
            self.packages[name] = path
            put(path, f"%NAME%\n{name}\n\n%VERSION%\n{version}\n\n%ARCH%\naarch64\n".encode())
        self.index = "".join("kernel/" + p + ":\n" for p in stage.DRIVERS)
        for tree in (self.source, self.root):
            put(tree / stage.MODULES / "modules.dep", self.index.encode())
            put(tree / stage.MODULES / "modules.dep.bin", b"index")
        for name, target in stage.SONAMES.items():
            put(self.source / "usr/lib" / target, b"library", 0o755)
            (self.source / "usr/lib" / name).symlink_to(target)
        for name in (*stage.BINS, stage.PLUGIN, *stage.DATA):
            put(self.source / name, b"package", files[name])
        elf = b"\x7fELF\x02\x01\x01" + bytes(9) + b"\x01\x00\xb7\x00"
        for name in stage.DRIVERS:
            put(self.source / stage.MODULES / "kernel" / name,
                elf + b"\0vermagic=" + stage.SELECT["RELEASE"].encode() + b" SMP\0")
        self.references = stage.references()
        for name, value in self.references.items():
            if isinstance(value, Path):
                path = self.parent / "scripts" / value.name
                put(path, ("fixture " + value.name).encode())
                self.references[name] = path
        stack.enter_context(patch.object(stage, "references", return_value=self.references))
        self.inputs = {name: ("fixture " + name).encode("ascii") for name in stage.FW_NAMES}
        for source, names in ((self.wifi, stage.FW["WIFI"]), (self.db, ("regulatory.db", "regulatory.db.p7s"))):
            for name in names:
                put(source / name, self.inputs[name])
            put(source / "MANIFEST.sha256", manifest({name: self.inputs[name] for name in names}))
        self.pins = {name: sha256(self.inputs[name]).hexdigest()
                     for name in ("regulatory.db", "regulatory.db.p7s")}
        # Use firmware.py's real manifest and pin validation with only fixture hashes.
        fw_globals = stage.FW["regulatory_files"].__globals__
        stack.enter_context(patch.dict(fw_globals, {"runpy": SimpleNamespace(
            run_path=lambda _: {"SHA256": self.pins})}))

    def install(self):
        stage.install(self.root, self.source, self.wifi, self.db)

    def refuse(self):
        before = leaves(self.root), dirs(self.root)
        with self.assertRaises((OSError, ValueError)):
            self.install()
        self.run.assert_not_called()
        self.assertEqual((leaves(self.root), dirs(self.root)), before)

    def test_install_exact_files_and_loader_checks(self):
        put(self.wifi / stage.FW["BT"][0], b"excluded")
        put(self.source / "etc/NetworkManager/system-connections/example", b"excluded")
        put(self.source / "usr/lib/NetworkManager/1.46.0-2/libnm-device-plugin-wwan.so", b"excluded")
        before = leaves(self.root), dirs(self.root)
        self.install()
        self.assertEqual(leaves(self.root), before[0] | stage.additions())
        self.assertEqual(dirs(self.root), before[1] | stage.directories())
        for name in stage.directories():
            self.assertEqual(stat.S_IMODE((self.root / name).stat().st_mode), 0o755)
        for name, obj in self.references.items():
            self.assertEqual((self.root / name).read_bytes(), obj if isinstance(obj, bytes) else obj.read_bytes())
        for name, data in self.inputs.items():
            path = self.root / stage.FW_DIR / name
            self.assertEqual((path.read_bytes(), stat.S_IMODE(path.stat().st_mode)), (data, 0o600))
        self.assertEqual((self.root / stage.MANIFEST).read_bytes(), manifest(self.inputs))
        self.assertEqual(self.run.call_args_list, [
            call(["chroot", "--userspec=1000:1000", str(self.root),
                  "/usr/lib/ld-linux-aarch64.so.1", "--list", "/" + name],
                 check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=15)
            for name in (*stage.BINS, stage.PLUGIN)])
        self.run.reset_mock()
        self.refuse()

    def test_no_cross_profile_or_unprivileged_install(self):
        self.guest.geteuid = lambda: 1000
        self.refuse()
        self.guest.geteuid = lambda: 0
        marker = self.root / "etc/akita-compact-mode"
        marker.chmod(0o644)
        put(marker, b"virt\n", 0o444)
        self.refuse()

    def test_reject_unsafe_runtime_prerequisites(self):
        for name, bad in (("etc/passwd", b"handset:x:1000:999::/home/handset:/bin/sh\n"),
                          ("etc/group", b"handset:x:1000:\nalias:x:1000:\n"),
                          ("etc/group", b"malformed\n"), ("etc/resolv.conf", b"preset"),
                          ("etc/modprobe.d/akita-lab.conf", b"blacklist brcmfmac\n")):
            with self.subTest(name=name):
                path = self.root / name
                good = path.read_bytes()
                put(path, bad)
                self.refuse()
                put(path, good)
        (self.root / "etc/systemd/system/NetworkManager.service").unlink()
        self.refuse()

    def test_version_and_library_mismatch(self):
        for name, path in self.packages.items():
            original = path.read_bytes()
            for bad in (original.replace(name.encode(), b"other"), original + b"%VERSION%\n1\n",
                        original.replace(stage.VERSIONS[name].encode(), b"2")):
                put(path, bad)
                self.refuse()
            put(path, original)
        link = self.source / "usr/lib/libndp.so.0"
        link.unlink()
        link.symlink_to("/outside")
        self.refuse()

    def test_module_index_and_version(self):
        for index in (self.index.split("\n", 1)[1], self.index.replace(":\n", ": kernel/extra.ko\n", 1)):
            for tree in (self.root, self.source):
                put(tree / stage.MODULES / "modules.dep", index.encode("ascii"))
            self.refuse()
        for tree in (self.root, self.source):
            put(tree / stage.MODULES / "modules.dep", self.index.encode("ascii"))
        path = self.root / stage.MODULES / "modules.dep.bin"
        put(path, b"different")
        self.refuse()
        put(path, b"index")
        module = self.source / stage.MODULES / "kernel" / stage.DRIVERS[0]
        put(module, module.read_bytes().replace(b"vermagic=", b"wrong="))
        self.refuse()

    def test_firmware_pins_and_closed_manifest(self):
        self.pins["regulatory.db.p7s"] = "0" * 64
        self.refuse()
        self.pins["regulatory.db.p7s"] = sha256(self.inputs["regulatory.db.p7s"]).hexdigest()
        path = self.wifi / "MANIFEST.sha256"
        good = path.read_bytes()
        put(path, good + manifest({stage.FW["BT"][0]: b"extra"}))
        self.refuse()
        put(path, good)
        blob = self.wifi / stage.FW["WIFI"][0]
        put(blob, b"different")
        self.refuse()
        blob.unlink()
        blob.symlink_to(self.db / "regulatory.db")
        self.refuse()

    def test_linked_inputs_and_preexisting_destinations(self):
        extra = self.parent / "outside"
        put(extra, b"untouched")
        link = self.root / stage.BINS[0]
        link.symlink_to(extra)
        self.refuse()
        link.unlink()
        link.symlink_to(self.parent / "dangling")
        self.refuse()
        link.unlink()
        link = self.root / "usr/lib/firmware"
        link.symlink_to(self.wifi)
        self.refuse()
        link.unlink()
        src = self.source / stage.PLUGIN
        src.unlink()
        src.symlink_to(extra)
        self.refuse()
        self.assertEqual(extra.read_bytes(), b"untouched")

    def test_unsafe_source_or_root_parent(self):
        path = self.root / "usr/share/polkit-1/rules.d"
        for mode in (0o775, 0o757, 0o777):
            path.chmod(mode)
            self.refuse()
        path.chmod(0o755)
        script = self.references[stage.LIB + "/control.py"]
        script.chmod(0o666)
        self.refuse()
        script.unlink()
        self.refuse()

    def test_abi_failure_removes_only_new_files(self):
        before = leaves(self.root), dirs(self.root)
        self.run.side_effect = [None, None, None, None, subprocess.CalledProcessError(1, ["fake"])]
        with self.assertRaises(subprocess.CalledProcessError):
            self.install()
        self.assertEqual((leaves(self.root), dirs(self.root)), before)


if __name__ == "__main__":
    unittest.main()
