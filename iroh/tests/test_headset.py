# SPDX-License-Identifier: GPL-2.0-only
"""Test a synthetic sysfs tree and mocked ALSA handles. No hardware access."""
import errno
import os
from pathlib import Path
import queue
import stat
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "client"))
import headset  # noqa: E402
import voice  # noqa: E402


class HeadsetTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.sys = base / "sys"
        self.snd = base / "dev/snd"
        self.snd.mkdir(parents=True)
        self.sound = self.sys / "class/sound"
        self.sound.mkdir(parents=True)
        self.hub = self.sys / "devices/platform/xhci/usb1"
        self.device = self.hub / "1-2" / "1-2.3"
        self.interface = self.device / "1-2.3:1.0"
        self.card = self.interface / "sound/card2"
        self.card.mkdir(parents=True)
        self.driver = self.sys / "bus/usb/drivers/snd-usb-audio"
        self.driver.mkdir(parents=True)
        (self.interface / "driver").symlink_to(self.driver)
        (self.interface / "bInterfaceClass").write_text("01\n")
        (self.hub / "bDeviceClass").write_text("09\n")
        (self.hub / "devnum").write_text("1\n")
        (self.device / "devnum").write_text("4\n")
        (self.card / "device").symlink_to(self.interface)
        (self.sound / "card2").symlink_to(self.card)
        self.nodes = {}
        for minor, direction in enumerate("cp", 30):
            name = "pcmC2D0" + direction
            pcm = self.card / name
            pcm.mkdir()
            (pcm / "dev").write_text(f"116:{minor}\n")
            (self.sound / name).symlink_to(pcm)
            self.nodes[self.snd / name] = SimpleNamespace(
                st_mode=stat.S_IFCHR, st_rdev=os.makedev(116, minor), st_dev=8, st_ino=minor)
        self.lib = Mock()
        for target, replacement in (
            ("headset._SYS", self.sys), ("headset._SND", self.snd),
            ("headset.lstat", self.fake_stat), ("headset._POLL_INTERVAL", 0.02),
            ("voice._alsa", lambda: self.lib),
        ):
            override = patch(target, replacement)
            override.start()
            self.addCleanup(override.stop)
        self.addCleanup(headset._bind_metadata.cache_clear)
        self.packets, self.errors = queue.Queue(), queue.Queue()
        self.configure_alsa()

    def fake_stat(self, path):
        if path not in self.nodes:
            raise FileNotFoundError(path)
        return self.nodes[path]

    def configure_alsa(self):
        def opened(handle, _name, capture, _flags):
            handle._obj.value = 10 + capture
            return 0

        def info(handle, result):
            result.value = handle.value
            return 0

        def read(_pcm, _address, length):
            if not self.read_once.is_set():
                self.read_once.set()
                return length  # Already zero-initialized synthetic silence.
            return -errno.EAGAIN

        def wait(_pcm, _timeout):
            time.sleep(0.005)
            return 0

        for name in ("set_params", "start", "drop", "close", "info_malloc",
                     "info_get_device", "info_get_subdevice", "hw_params_malloc",
                     "hw_params_current", "hw_params_is_half_duplex"):
            getattr(self.lib, "snd_pcm_" + name).return_value = 0
        self.read_once = threading.Event()
        self.lib.snd_pcm_open.side_effect = opened
        self.lib.snd_pcm_info.side_effect = info
        self.lib.snd_pcm_info_get_card.return_value = 2
        self.lib.snd_pcm_info_get_stream.side_effect = lambda meta: meta.value - 10
        self.lib.snd_pcm_readi.side_effect = read
        self.lib.snd_pcm_writei.return_value = -errno.EAGAIN
        self.lib.snd_pcm_wait.side_effect = wait

    def create(self):
        call = headset.headset_factory(2)(self.packets.put, self.errors.put)
        self.addCleanup(call.stop)
        return call

    def assert_rejected(self):
        with self.assertRaisesRegex(ValueError, "^USB headset unavailable$"):
            headset.headset_factory(2)
        self.lib.snd_pcm_open.assert_not_called()

    def assert_failed_call(self, call):
        self.assertEqual(self.errors.get(timeout=2), "Voice audio unavailable")
        call.stop()
        self.assertTrue(self.errors.empty())
        self.assertFalse(any(t.is_alive() for t in call._workers))

    def test_selection_is_explicit_and_passive(self):
        for invalid in (True, None, "2", -1, 32, "2,0", 2.0):
            with self.subTest(card=invalid), self.assertRaises(ValueError):
                headset.HeadsetVoice(None, None, card=invalid)
        with self.assertRaises(ValueError):
            headset.headset_factory(1)  # Never select the available card 2.
        call = self.create()
        call.stop()
        call.start()
        self.lib.snd_pcm_open.assert_not_called()
        self.lib.snd_pcm_start.assert_not_called()
        self.assertTrue(self.packets.empty())

    def test_topology_and_data_role(self):
        role = self.sys / "class/typec/port0/data_role"
        role.parent.mkdir(parents=True)
        role.write_text("device [host]\n")
        headset.headset_factory(2)
        for path, text in ((role, "host [device]"), (self.hub / "bDeviceClass", "ff"),
                           (self.hub / "devnum", "2"), (self.interface / "bInterfaceClass", "ff")):
            with self.subTest(path=path):
                original = path.read_text()
                path.write_text(text)
                self.assert_rejected()
                path.write_text(original)
        (self.interface / "driver").unlink()
        self.assert_rejected()

    def test_both_hardware_nodes_must_match_device_zero(self):
        path = self.snd / "pcmC2D0p"
        node = self.nodes.pop(path)
        self.nodes[self.snd / "pcmC2D1p"] = node
        self.assert_rejected()
        self.nodes[path] = node
        node.st_mode = stat.S_IFREG
        self.assert_rejected()
        node.st_mode = stat.S_IFCHR
        node.st_rdev = os.makedev(116, 100)
        self.assert_rejected()
        node.st_rdev = os.makedev(116, 31)
        target = self.sound / "pcmC2D0p"
        other = self.interface / "sound/card3/pcmC2D0p"
        other.mkdir(parents=True)
        (other / "dev").write_text("116:31\n")
        target.unlink()
        target.symlink_to(other)
        self.assert_rejected()

    def test_replacement_between_preflight_and_answer(self):
        call = self.create()
        (self.device / "devnum").write_text("5\n")
        call.start()
        self.assert_failed_call(call)
        self.lib.snd_pcm_open.assert_not_called()

    def test_duplex_opens_once_then_unplug_closes_both(self):
        call = self.create()
        call.start()
        call.start()
        self.assertTrue(6 <= len(self.packets.get(timeout=2)) <= 512)
        self.assertEqual(sorted(x.args[1:] for x in self.lib.snd_pcm_open.call_args_list),
                         [(b"plughw:2,0,0", 0, 1), (b"plughw:2,0,0", 1, 1)])
        for params in self.lib.snd_pcm_set_params.call_args_list:
            self.assertEqual(params.args[1:], (2, 3, 1, 8000, 1, 80000))
        self.lib.snd_pcm_start.assert_called_once()
        self.assertEqual(voice._DEVICE, b"hw:Loopback,0,0")
        self.nodes.pop(self.snd / "pcmC2D0c")
        self.assert_failed_call(call)
        self.assertEqual(self.lib.snd_pcm_close.call_count, 2)
        self.assertEqual(self.lib.snd_pcm_drop.call_count, 2)
        call.start()
        self.assertEqual(self.lib.snd_pcm_open.call_count, 2)

    def test_misrouted_and_half_duplex_handles_never_start(self):
        for name, bad in (("info_get_card", 4), ("info_get_device", 1),
                          ("info_get_subdevice", 1), ("hw_params_is_half_duplex", 1)):
            with self.subTest(name=name):
                fn = getattr(self.lib, "snd_pcm_" + name)
                good = fn.return_value
                fn.return_value = bad
                call = self.create()
                call.start()
                self.assert_failed_call(call)
                fn.return_value = good
                self.lib.snd_pcm_start.assert_not_called()
                self.lib.snd_pcm_readi.assert_not_called()
                self.lib.snd_pcm_writei.assert_not_called()
                self.assertEqual(self.lib.snd_pcm_open.call_count, self.lib.snd_pcm_close.call_count)

    def test_busy_playback_never_releases_capture(self):
        capture_checked = threading.Event()
        opened = self.lib.snd_pcm_open.side_effect

        def open_one(handle, name, capture, flags):
            if capture:
                return opened(handle, name, capture, flags)
            capture_checked.wait(1)
            return -errno.EBUSY

        self.lib.snd_pcm_open.side_effect = open_one
        self.lib.snd_pcm_hw_params_free.side_effect = lambda _params: capture_checked.set()
        call = self.create()
        call.start()
        self.assert_failed_call(call)
        self.assertTrue(capture_checked.is_set())
        self.lib.snd_pcm_start.assert_not_called()
        self.lib.snd_pcm_readi.assert_not_called()
        self.lib.snd_pcm_close.assert_called_once()

    def test_hangup_during_duplex_setup(self):
        blocked, release, checked = threading.Event(), threading.Event(), threading.Event()
        opened = self.lib.snd_pcm_open.side_effect

        def delayed(handle, name, capture, flags):
            if not capture:
                blocked.set()
                release.wait(3)
            return opened(handle, name, capture, flags)

        self.lib.snd_pcm_open.side_effect = delayed
        self.lib.snd_pcm_hw_params_free.side_effect = lambda _params: checked.set()
        call = self.create()
        self.addCleanup(release.set)
        call.start()
        self.assertTrue(blocked.wait(2) and checked.wait(2))
        before = time.monotonic()
        call.stop()
        self.assertLess(time.monotonic() - before, 0.5)
        release.set()
        call.stop()
        self.assertTrue(self.errors.empty() and self.packets.empty())
        self.lib.snd_pcm_start.assert_not_called()
        self.lib.snd_pcm_readi.assert_not_called()
        self.lib.snd_pcm_writei.assert_not_called()
        self.assertEqual(self.lib.snd_pcm_close.call_count, 2)


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux ALSA only")
class NullTest(unittest.TestCase):
    def test_null_cannot_pass_as_usb(self):
        def verify(lib, pcm, capture):
            headset._verify_handle(lib, pcm, 2, capture)

        for capture in (False, True):
            with self.subTest(capture=capture), self.assertRaises(ValueError):
                with voice._stream(capture, threading.Event(), device=b"null",
                                   resample=True, verify=verify):
                    self.fail("Null PCM was accepted as a headset")


if __name__ == "__main__":
    unittest.main()
