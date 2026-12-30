# SPDX-License-Identifier: GPL-2.0-only
"""Mock USB identity, ALSA functions, clock and worker. Never touch a device."""

import errno
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import voice_alsa as audio  # noqa: E402


class HeadsetTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(audio.C, "CDLL", side_effect=AssertionError))
        self.enterContext(patch.object(audio.threading, "Thread"))
        self.identity = self.enterContext(patch.object(audio, "identity", return_value="pinned"))
        self.lib = Mock()
        for name in ("open", "set_params", "info_malloc", "info", "info_get_device", "info_get_subdevice",
                     "prepare", "start", "drop", "close"):
            getattr(self.lib, "snd_pcm_" + name).return_value = 0
        self.lib.snd_pcm_info_get_card.return_value = 3
        self.lib.snd_pcm_info_get_stream.return_value = 1

    def test_selection_requires_one_card_and_never_follows_replacement(self):
        def identity(index, **kwargs):
            if index != 3:
                raise OSError
            return "pinned"

        self.identity.side_effect = identity
        factory, name = audio.headset(None)
        self.assertIn("card 3", name)
        factory.check_permission()
        self.identity.assert_called_with(3, check_access=True)
        self.identity.side_effect = None
        self.identity.return_value = "replaced"
        with self.assertRaises(OSError):
            factory.check_permission()
        with self.assertRaises(OSError):
            audio.headset(None)
        self.identity.side_effect = OSError
        with self.assertRaises(OSError):
            audio.headset(None)
        with self.assertRaises(OSError):
            audio.headset(3)

    def test_stream_resamples_only_selected_usb_card_and_never_drains(self):
        with audio.stream(self.lib, 3, True) as mic:
            self.assertEqual(self.lib.snd_pcm_open.call_args.args[1:], (b"plughw:3,0,0", 1, 1))
            self.lib.snd_pcm_set_params.assert_called_once_with(mic, 2, 3, 1, 16000, 1, 60000)
            self.lib.snd_pcm_start.assert_not_called()
        self.lib.snd_pcm_drop.assert_called_once_with(mic)
        self.lib.snd_pcm_close.assert_called_once_with(mic)
        self.lib.snd_pcm_drain.assert_not_called()

    def test_redirected_card_is_rejected_before_start(self):
        self.lib.snd_pcm_info_get_card.return_value = 4
        with self.assertRaises(OSError), audio.stream(self.lib, 3, True):
            self.fail("Wrong card accepted")
        self.lib.snd_pcm_start.assert_not_called()
        self.lib.snd_pcm_drop.assert_called_once()
        self.lib.snd_pcm_close.assert_called_once()

    def test_late_frames_are_discarded_and_mute_clears_mic_buffers(self):
        with patch.object(audio.time, "monotonic_ns", return_value=10_000_000_000) as clock:
            device = audio.Audio(3, "pinned")
            for _ in range(12):
                device.receive(bytes(640))
            self.assertEqual(len(device.playback), 3)
            device.recorded = (clock.return_value, bytes(640))
            clock.return_value += 100_000_000
            self.assertIsNone(device.capture())
            self.lib.snd_pcm_readi.side_effect = [120, 200, -errno.EAGAIN, 320]
            with patch.object(device.stopped, "wait", side_effect=[False, False, True]):
                device._pump(self.lib, "mic", "output")
            self.lib.snd_pcm_writei.assert_not_called()
            self.assertIsNotNone(device.recorded)
            device.mute(True)
            self.assertIsNone(device.capture())
            device.stop()
            self.assertFalse(device.playback)
            with self.assertRaises(OSError):
                device.capture()

    def test_playback_rechecks_deadline_after_dequeue_and_capture_preserves_first_read_time(self):
        device = audio.Audio(3, "pinned")
        with patch.object(audio.time, "monotonic_ns", return_value=10_000_000_000) as clock:
            first = clock.return_value
            device.receive_before(bytes(640), first + 1_000_000)

            def read(*args):
                clock.return_value += 5_000_000
                return 160

            self.lib.snd_pcm_readi.side_effect = read
            with patch.object(device.stopped, "wait", side_effect=[False, False, True]):
                device._pump(self.lib, "mic", "output")
            self.lib.snd_pcm_writei.assert_not_called()
            self.assertEqual(device.capture(), bytes(640))
            self.assertEqual(device.capture_ns, first)

    def test_mute_drops_mic_but_allows_playback_and_unmute_restarts_capture(self):
        device = audio.Audio(3, "pinned")
        self.lib.snd_pcm_readi.side_effect = [160, 320]
        self.lib.snd_pcm_writei.return_value = 320

        def iterations():
            yield False
            device.mute(True)
            device.receive(bytes(640))
            yield False
            device.mute(False)
            yield False
            yield True

        with patch.object(device.stopped, "wait", side_effect=iterations()):
            device._pump(self.lib, "mic", "output")
        self.lib.snd_pcm_drop.assert_called_once_with("mic")
        self.assertEqual(self.lib.snd_pcm_start.call_args_list, [call("mic"), call("mic")])
        self.assertEqual([c.args[2] for c in self.lib.snd_pcm_readi.call_args_list], [320, 320])
        self.lib.snd_pcm_writei.assert_called_once()

    def test_unplug_or_permission_loss_reports_only_fixed_failure(self):
        device = audio.Audio(3, "pinned")
        self.identity.side_effect = PermissionError("fixture")
        device._run()
        with self.assertRaisesRegex(OSError, "^Headset unavailable$"):
            device.capture()
        self.lib.snd_pcm_open.assert_not_called()

    def test_late_ui_poll_cannot_revive_audio_after_both_threads_stall(self):
        for muted, gap in ((False, 1.25), (True, 1.0)):
            with self.subTest(muted=muted), patch.object(audio.time, "monotonic", return_value=10) as clock:
                device = audio.Audio(3, "pinned")
                device.mute(muted)
                for stamp in (10.75, 11.5):
                    clock.return_value = stamp
                    self.assertIsNone(device.capture())
                    self.assertEqual(device.poll_time, stamp)
                device.receive(bytes(640))
                if not muted:
                    device.recorded = audio.time.monotonic_ns(), bytes(640)
                clock.return_value += gap
                with self.assertRaisesRegex(OSError, "^Headset unavailable$"):
                    device.capture()
                self.assertEqual(device.poll_time, 11.5)
                self.assertTrue(device.stopped.is_set())
                self.assertFalse(device.playback)
                self.assertIsNone(device.recorded)
                device._pump(self.lib, "mic", "output")
                self.lib.snd_pcm_start.assert_not_called()
                self.lib.snd_pcm_writei.assert_not_called()

    def test_worker_rechecks_heartbeat_after_slow_identity_check(self):
        with patch.object(audio.time, "monotonic", return_value=10) as clock:
            device = audio.Audio(3, "pinned")

            def slow_identity(*args, **kwargs):
                clock.return_value = 11.25
                return "pinned"

            self.identity.side_effect = slow_identity
            with patch.object(device.stopped, "wait", side_effect=[False, True]), self.assertRaises(OSError):
                device._pump(self.lib, "mic", "output")
            self.assertTrue(device.stopped.is_set())
            self.lib.snd_pcm_start.assert_not_called()
            self.lib.snd_pcm_readi.assert_not_called()
            with self.assertRaises(OSError):
                device.capture()


if __name__ == "__main__":
    unittest.main()
