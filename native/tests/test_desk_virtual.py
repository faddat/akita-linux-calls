# SPDX-License-Identifier: GPL-2.0-only
"""Offline argument checks only. No QEMU, network, SSH or bundle needed."""

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact import preview  # noqa: E402
from compact.desk import virtual  # noqa: E402


FOLDER = Path("/private/desktop preview")
USER = ("user,id={},restrict=on,ipv6=off,net=10.77.0.0/24,"
        "host=10.77.0.254,dhcpstart=10.77.0.11,")


def values(argv, option):
    return [argv[i + 1] for i, flag in enumerate(argv) if flag == option]


class VirtualTests(unittest.TestCase):
    def test_no_pack_mac_link_has_no_upload_ports_or_sound_devices(self):
        argv = virtual.compact_link(FOLDER, 78, headless=True, accel="hvf")
        self.assertEqual(values(argv, "-netdev"), ["socket,id=lan,fd=78"])
        self.assertEqual(values(argv, "-m"), ["1600M"])
        self.assertEqual(values(argv, "-display"), ["none"])
        self.assertNotIn("-audiodev", argv)
        self.assertIn("virtio-net-pci,netdev=lan,mac=52:54:00:aa:77:01", values(argv, "-device"))
        for fd in (0, 1, 2, False, 4.0, "9", None, -1):
            with self.assertRaises(ValueError):
                virtual.compact_link(FOLDER, fd)

    def assert_phone(self, argv, peer):
        self.assertNotIn("-nic", argv)
        self.assertEqual([d for d in values(argv, "-device") if "net" in d],
                         [f"virtio-net-pci,netdev=lan,mac=52:54:00:aa:77:0{peer}"])
        self.assertEqual(values(argv, "-append"), [
            f"console=null rdinit=/init akita.lab=virt akita.panel=portrait akita.peer={peer} net.ifnames=0 panic=0"])
        self.assertEqual(values(argv, "-kernel"), [str(FOLDER / "Image")])
        self.assertEqual(values(argv, "-initrd"), [str(FOLDER / "initramfs.cpio.lz4")])
        self.assertEqual(values(argv, "-m"), ["4G"])
        self.assertEqual(values(argv, "-audiodev"), ["none,id=quiet"])
        self.assertIn("virtio-sound-pci,audiodev=quiet", values(argv, "-device"))
        self.assertIn("virtio-gpu-pci,xres=1080,yres=2400,edid=off", values(argv, "-device"))
        self.assertEqual(values(argv, "-serial"), ["none"])
        self.assertEqual(values(argv, "-monitor"), ["none"])
        self.assertTrue(set(argv).isdisjoint({"-net", "-qmp", "-chardev", "-drive", "-blockdev",
                                             "-audio", "-usb", "-fsdev", "-virtfs"}))

    def test_single_restricted_localhost_upload(self):
        for platform, display in (("linux", "gtk"), ("darwin", "cocoa")):
            with self.subTest(platform=platform), patch.object(sys, "platform", platform):
                argv = virtual.command(FOLDER, ports=(1024,), accel="tcg")
                self.assert_phone(argv, 1)
                self.assertEqual(values(argv, "-display"), [f"{display},zoom-to-fit=on"])
                self.assertEqual(values(argv, "-cpu"), ["max"])
                self.assertEqual(values(argv, "-netdev"), [
                    USER.format("lan") + "hostfwd=tcp:127.0.0.1:1024-10.77.0.1:24829"])

    def test_pair_shares_one_uploader_and_the_original_private_link(self):
        one, two = (virtual.command(FOLDER, i, pair=True, headless=True, accel="hvf", ports=(65535, 2048))
                    for i in (1, 2))
        for peer, argv in enumerate((one, two), 1):
            self.assert_phone(argv, peer)
            self.assertEqual(values(argv, "-display"), ["none"])
            self.assertEqual(values(argv, "-cpu"), ["host"])
        self.assertEqual(values(one, "-netdev"), [
            "stream,id=link,addr.type=unix,addr.path=link.sock,server=on",
            "hubport,id=wire,hubid=0,netdev=link",
            USER.format("pack") + "hostfwd=tcp:127.0.0.1:65535-10.77.0.1:24829,"
                                  "hostfwd=tcp:127.0.0.1:2048-10.77.0.2:24829",
            "hubport,id=upload,hubid=0,netdev=pack",
            "hubport,id=lan,hubid=0",
        ])
        self.assertEqual(values(two, "-netdev"), ["stream,id=lan,addr.type=unix,addr.path=link.sock,server=off"])
        self.assertNotIn("hostfwd", " ".join(two))

    def test_one_phone_with_private_descriptor_for_mac(self):
        argv = virtual.command(FOLDER, ports=(45101,), peer_fd=91)
        self.assert_phone(argv, 1)
        self.assertEqual(values(argv, "-netdev"), [
            "socket,id=link,fd=91",
            "hubport,id=wire,hubid=0,netdev=link",
            USER.format("pack") + "hostfwd=tcp:127.0.0.1:45101-10.77.0.1:24829",
            "hubport,id=upload,hubid=0,netdev=pack",
            "hubport,id=lan,hubid=0",
        ])
        with self.assertRaises(ValueError):
            virtual.command(FOLDER, ports=(), peer_fd=91)
        with self.assertRaises(ValueError):
            virtual.command(FOLDER, pair=True, ports=(45101, 45102), peer_fd=91)
        for invalid in (True, -1, 2, "3", 0, "4,listen=1"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                virtual.command(FOLDER, ports=(45101,), peer_fd=invalid)

    def test_empty_ports_preserve_compact_network_and_other_options(self):
        for pair, peer in ((False, 1), (True, 1), (True, 2)):
            with self.subTest(pair=pair, peer=peer), patch.object(preview, "accelerator", return_value="kvm"):
                expected = preview.command(FOLDER, peer, pair=pair)
                expected[expected.index("-m") + 1] = "4G"
                expected += ["-audiodev", "none,id=quiet", "-device", "virtio-sound-pci,audiodev=quiet"]
                self.assertEqual(virtual.command(FOLDER, peer, pair=pair, ports=()), expected)

    def test_reject_invalid_ports_even_on_secondary_phone(self):
        for invalid in (None, 1234, [1234], (1000,), (65536,), (-1,), (False,), (1024.0,),
                        ("12000",), ("1234,guestfwd=tcp",), ([],), (1234, 5678)):
            with self.subTest(ports=invalid), self.assertRaises(ValueError):
                virtual.command(FOLDER, ports=invalid)
        for invalid in ((1111,), (2222, 2222), (3456, 7890, 1234), (1024, 1023), (1024, "1025")):
            for peer in (1, 2):
                with self.subTest(ports=invalid, peer=peer), self.assertRaises(ValueError):
                    virtual.command(FOLDER, peer, pair=True, ports=invalid)

    def test_validate_mode_and_preview_arguments(self):
        for bad in (dict(peer=2), dict(peer=True), dict(peer=1.0), dict(pair="no"), dict(accel="invalid")):
            with self.subTest(options=bad), self.assertRaises(ValueError):
                virtual.command(FOLDER, ports=(4444,), **bad)
        with self.assertRaises(ValueError):
            virtual.command(Path("relative"), ports=(4444,))


if __name__ == "__main__":
    unittest.main()
