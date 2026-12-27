# SPDX-License-Identifier: GPL-2.0-only
"""Simulated encrypted call checks. No services or real SIP traffic."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lab_call


class TLSChecks(unittest.TestCase):
    def test_plain_requires_explicit_opt_in_to_test_tls(self):
        with patch.object(lab_call, "remote", return_value=b"plain\n"):
            self.assertIsNone(lab_call.tls_status("one"))
            with self.assertRaises(RuntimeError):
                lab_call.tls_status("one", require=True)

    def test_count_input_is_strict(self):
        for entry in (b"", b"3 1", b"1 0 -1", b"1 0 1 0", b"0 1 1234567890123", b"raw account"):
            with self.subTest(entry=entry), patch.object(lab_call, "remote", return_value=entry):
                with self.assertRaisesRegex(RuntimeError, "^one returned an invalid TLS summary$"):
                    lab_call.tls_status("one")

    @patch("builtins.print")
    def test_requires_all_three_new_events(self, _):
        baseline = (11, 3, 2)
        for invalid in (b"plain", b"11 4 3", b"16 3 3", b"16 4 2"):
            with patch.object(lab_call, "remote", return_value=invalid):
                with self.assertRaises(RuntimeError):
                    lab_call.check_tls_progress("two", baseline, False)
        with patch.object(lab_call, "remote", return_value=b"16 4 3\n"):
            lab_call.check_tls_progress("two", baseline, False)

    @patch("builtins.print")
    def test_decline_needs_signaling_but_no_new_audio(self, _):
        for invalid in (b"11 4 2", b"16 4 3", b"16 4 1"):
            with patch.object(lab_call, "remote", return_value=invalid):
                with self.assertRaises(RuntimeError):
                    lab_call.check_tls_progress("two", (11, 3, 2), True)
        with patch.object(lab_call, "remote", return_value=b"16 3 2"):
            lab_call.check_tls_progress("two", (11, 3, 2), True)
