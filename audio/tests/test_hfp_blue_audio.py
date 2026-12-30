# SPDX-License-Identifier: GPL-2.0-only
"""Synthetic PCM and D-Bus replies. No sockets, system bus or audio devices."""

import importlib.util
import os
from pathlib import Path
import stat
import struct
import sys
from types import SimpleNamespace
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
HF, AG = "02:00:00:00:00:01", "02:00:00:00:00:02"
DEVICE = "/org/bluez/hci0/dev_02_00_00_00_00_01"
BASE = "/org/bluealsa/hci0/dev_02_00_00_00_00_01/hfpag/"
PCM = "org.bluealsa.PCM1"
SAMPLES = (-32768, -1, 0, 32767) * 40
NARROW = struct.pack("<160h", *SAMPLES)
WIDE = struct.pack("<320h", *(x for x in SAMPLES for _ in range(2)))


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


with mock.patch.dict(sys.modules, {"voice_lab": load(ROOT / "iroh/chat/linux/voice_lab.py")}):
    blue = load(ROOT / "audio/headset-lab/blue_audio.py")


class BlueAudioTests(unittest.TestCase):
    def setUp(self):
        self.now = 10_000_000_000
        self.enterContext(mock.patch.object(blue, "time", SimpleNamespace(monotonic_ns=lambda: self.now)))
        self.bus = mock.Mock()
        self.bus.call_blocking.side_effect = self.call
        self.guard = mock.Mock(return_value=True)
        self.system_bus = mock.Mock(return_value=self.bus)
        self.enterContext(mock.patch.dict(sys.modules, {
            "lab_guard": SimpleNamespace(isolated_pair=self.guard),
            "dbus": SimpleNamespace(SystemBus=self.system_bus),
        }))
        self.owners = {"org.bluez": ":1.7", "org.bluealsa": ":1.8"}
        self.adapter = {"Address": AG}
        self.device = {"Address": HF, "Adapter": "/org/bluez/hci0", "Connected": True}
        self.objects = {
            BASE + mode: {PCM: {
                "Mode": mode, "Device": DEVICE, "Transport": "HFP-AG", "Codec": "CVSD",
                "Sampling": 8000, "Channels": 1, "Format": 0x8210, "Sequence": 0, "Running": True,
            }}
            for mode in ("source", "sink")
        }
        self.opened = []
        self.io = mock.Mock(O_RDONLY=os.O_RDONLY, O_WRONLY=os.O_WRONLY, O_ACCMODE=os.O_ACCMODE)
        self.io.fstat.side_effect = lambda fd: SimpleNamespace(st_mode=stat.S_IFSOCK if fd % 2 else stat.S_IFIFO)
        self.io.write.side_effect = lambda fd, data: len(data)
        self.io.read.side_effect = BlockingIOError
        self.fc = mock.Mock()
        self.fc.fcntl.side_effect = lambda fd, _: {10: os.O_WRONLY, 12: os.O_RDONLY}[fd]
        self.fc.ioctl.return_value = bytes(4)
        self.enterContext(mock.patch.object(blue, "os", self.io))
        self.enterContext(mock.patch.object(blue, "fcntl", self.fc))
        self.factory = blue.Headset(HF, AG)
        self.audio = self.factory()

    def call(self, owner, path, interface, method, signature, args, *, timeout):
        if method == "GetNameOwner":
            return self.owners[args[0]]
        if method == "GetAll" and owner == ":1.7":
            return {"/org/bluez/hci0": self.adapter, DEVICE: self.device}[path]
        if method == "GetManagedObjects" and owner == ":1.8" and path == "/org/bluealsa":
            return self.objects
        if method == "Open" and owner == ":1.8" and interface == PCM and not signature and not args:
            base = {BASE + "sink": 10, BASE + "source": 12}[path]
            self.opened.append(path)
            return tuple(SimpleNamespace(take=mock.Mock(return_value=fd)) for fd in (base, base + 1))
        raise AssertionError("Unexpected bus operation")

    def read(self, *chunks):
        self.io.read.side_effect = [*chunks, BlockingIOError()]
        self.audio._read(12, self.now)

    def test_convert_signed_little_endian_and_avoid_overflow(self):
        self.assertEqual(blue._upsample(NARROW), WIDE)
        self.assertEqual(blue._downsample(WIDE), NARROW)
        self.assertEqual(blue._downsample(struct.pack("<4h", -32768, 32767, 7, 3) * 80),
                         struct.pack("<2h", -1, 5) * 80)

    def test_no_device_or_bus_until_guard_passes(self):
        self.guard.assert_not_called()
        self.assertIsNot(self.audio, self.factory())
        for hf, ag in ((AG, AG), (HF, "default"), (None, AG), ("hci1", AG)):
            with self.assertRaises(OSError):
                blue.Headset(hf, ag)
        self.factory.check_permission()
        self.guard.assert_called_once_with(HF, AG)
        for result in (False, None, ValueError("not isolated")):
            self.guard.side_effect = [result, result]
            with self.assertRaises(OSError):
                self.factory.check_permission()
            audio = self.factory()
            audio.start()
            audio._worker.join(1)
            with self.assertRaises(OSError):
                audio.capture()
        self.system_bus.assert_not_called()

    def test_open_exact_pair_and_close_all_fds(self):
        self.audio.mute(False)
        self.audio.receive(WIDE)
        with mock.patch.object(self.audio._stopped, "wait", side_effect=[False, True]):
            self.audio._run()
        self.system_bus.assert_called_once_with(private=True)
        self.assertEqual(self.opened, [BASE + "sink", BASE + "source"])
        self.io.set_blocking.assert_has_calls([mock.call(10, False), mock.call(12, False)])
        self.io.read.assert_called_once_with(12, 4096)
        self.io.write.assert_called_once_with(10, NARROW)
        self.assertEqual(self.io.close.call_args_list, [mock.call(fd) for fd in (13, 12, 11, 10)])
        self.bus.close.assert_called_once_with()
        with self.assertRaises(OSError):
            self.audio.capture()

    def test_partial_open_cleanup_and_stop_race(self):
        for stop in (False, True):
            audio = self.factory()
            self.opened.clear()
            self.io.close.reset_mock()
            self.bus.close.reset_mock()

            def call(*args, **kwargs):
                if args[3] == "Open":
                    if self.opened:
                        raise OSError("lost source")
                    if stop:
                        audio.stop()
                return self.call(*args, **kwargs)

            self.bus.call_blocking.side_effect = call
            audio._run()
            self.assertEqual(self.opened, [BASE + "sink"])
            self.assertEqual(self.io.close.call_args_list, [mock.call(11), mock.call(10)])
            self.bus.close.assert_called_once_with()
            self.io.write.assert_not_called()
            self.io.read.assert_not_called()

    def test_wrong_fd_direction_closes_data_and_controller(self):
        self.fc.fcntl.side_effect = None
        self.fc.fcntl.return_value = os.O_RDONLY
        self.audio._run()
        self.assertEqual(self.opened, [BASE + "sink"])
        self.assertEqual(self.io.close.call_args_list, [mock.call(11), mock.call(10)])

    def test_lost_guard_or_reconnected_device_aborts_before_next_read(self):
        for reason in ("guard", "reconnect"):
            audio = self.factory()
            self.guard.return_value = True
            self.io.close.reset_mock()
            self.opened.clear()

            def lose_route(_timeout):
                self.now += 500_000_000
                if reason == "guard":
                    self.guard.return_value = False
                else:
                    for pcm in self.objects.values():
                        pcm[PCM]["Sequence"] += 1
                return False

            with mock.patch.object(audio._stopped, "wait", side_effect=lose_route):
                audio._run()
            self.assertEqual(self.opened, [BASE + "sink", BASE + "source"])
            self.assertEqual(self.io.close.call_count, 4)
            self.io.read.assert_not_called()
            self.io.write.assert_not_called()
            with self.assertRaises(OSError):
                audio.capture()

    def test_failing_controller_take_closes_owned_stream(self):
        def fail(*args, **kwargs):
            result = self.call(*args, **kwargs)
            if args[3] == "Open":
                result[1].take.side_effect = OSError("missing control")
            return result

        self.bus.call_blocking.side_effect = fail
        self.audio._run()
        self.io.close.assert_called_once_with(10)
        self.bus.close.assert_called_once_with()

    def test_reject_foreign_or_replaced_route(self):
        route = blue._Route(self.bus, self.factory)
        route.check()
        for props, change in (
            (self.owners, {"org.bluealsa": ":1.33"}),
            (self.owners, {"org.bluez": ":1.34"}),
            (self.adapter, {"Address": HF}),
            (self.device, {"Adapter": "/org/bluez/hci1"}),
            (self.device, {"Address": AG}),
            (self.device, {"Connected": False}),
            (self.objects, {BASE + "other": {PCM: {}}}),
        ):
            with mock.patch.dict(props, change), self.assertRaises(OSError):
                route.check()
        for key, value in (
            ("Sequence", 1), ("Device", "wrong"), ("Mode", "sink"), ("Codec", "mSBC"),
            ("Transport", "HFP-HF"), ("Sampling", 16000), ("Channels", 2),
            ("Format", 0x4210), ("Running", False),
        ):
            with self.subTest(key=key), mock.patch.dict(self.objects[BASE + "source"][PCM], {key: value}):
                with self.assertRaises(OSError):
                    route.check(running=True)
        self.assertFalse(self.opened)

    def test_capture_partial_latest_and_freshness(self):
        self.read(NARROW)  # startup backlog
        self.assertIsNone(self.audio.capture())
        self.read(NARROW[:120])
        self.assertIsNone(self.audio.capture())
        self.now += 12_500_000
        self.read(NARROW[120:])
        self.assertEqual(self.audio.capture(), WIDE)
        self.assertEqual(self.audio.capture_ns, self.now - 20_000_000)
        self.assertIsNone(self.audio.capture())
        self.read(bytes(320) + NARROW)
        self.assertEqual(self.audio.capture(), WIDE)
        self.read(NARROW)
        self.now += blue.FRAME_AGE_NS
        self.assertIsNone(self.audio.capture())
        self.read(NARROW)
        self.assertIsNone(self.audio.capture())  # stale pipe after scheduler gap
        self.read(NARROW * 4)
        self.assertIsNone(self.audio.capture())

    def test_mute_discards_partial_and_backlog_but_keeps_downlink(self):
        self.read()
        self.read(bytes(396))
        self.audio.mute(True)
        self.assertIsNone(self.audio.capture())
        self.read(bytes(640))
        self.assertIsNone(self.audio.capture())
        self.audio.receive(WIDE)
        self.audio._write(10)
        self.io.write.assert_called_once_with(10, NARROW)
        self.audio.mute(False)
        self.read(bytes(320))
        self.assertIsNone(self.audio.capture())
        self.read(NARROW)
        self.assertEqual(self.audio.capture(), WIDE)

    def test_bounded_output_and_expiry_on_backpressure(self):
        for i in range(6):
            self.audio.receive(bytes([i]) * 640)
        self.fc.ioctl.return_value = struct.pack("i", 641)
        self.audio._write(10)
        self.io.write.assert_not_called()
        self.fc.ioctl.return_value = bytes(4)
        self.audio._write(10)
        self.io.write.assert_called_once_with(10, bytes([3]) * 320)
        self.now += blue.FRAME_AGE_NS
        for expires in (False, self.now, self.now - 1, 1 << 64):
            self.audio.receive_before(WIDE, expires)
        self.audio._write(10)
        self.assertEqual(self.io.write.call_count, 1)
        self.audio.receive_before(WIDE, self.now + 1)
        self.io.write.side_effect = BlockingIOError
        self.audio._write(10)
        self.now += 1
        self.audio._write(10)
        self.assertEqual(self.io.write.call_count, 2)

    def test_expiry_immediately_before_write(self):
        def delay(*args):
            self.now += 1
            return bytes(4)

        self.fc.ioctl.side_effect = delay
        self.audio.receive_before(WIDE, self.now + 1)
        self.audio._write(10)
        self.io.write.assert_not_called()
        with self.assertRaises(OSError):
            self.audio.receive(bytes(639))

    def test_eof_short_write_and_heartbeat_loss(self):
        with self.assertRaises(OSError):
            self.read(b"")
        self.audio.receive(WIDE)
        self.io.write.side_effect = lambda *_: 8
        with self.assertRaises(OSError):
            self.audio._write(10)
        self.now += 1_000_000_000
        with self.assertRaises(OSError):
            self.audio.capture()
        self.assertFalse(self.audio._playback)
        self.audio.stop()
        self.audio.stop()
        with self.assertRaises(OSError):
            self.audio.start()
        with self.assertRaises(OSError):
            self.audio.receive(WIDE)


if __name__ == "__main__":
    unittest.main()
