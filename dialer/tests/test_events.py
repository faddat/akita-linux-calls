# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from call_events import mute_event, registration_event


class MenuEvents(unittest.TestCase):
    def test_mute(self):
        self.assertIs(mute_event("\x1b[31mcall muted\x1b[0m\r"), True)
        self.assertIs(mute_event("call un-muted"), False)
        for text in ["/mute", "Call mute/un-mute", "peer: call muted", "call un-muted by caller"]:
            self.assertIsNone(mute_event(text))

    def test_registration(self):
        account = ("alice", "10.89.0.1")
        good = "alice@10.89.0.1: (prio 0) {0/UDP/v4} 200 OK (kamailio) [1 binding]"
        bad = "reg: sip:alice@10.89.0.1 (prio 0): 401 Unauthorized (kamailio)"
        self.assertEqual(registration_event(good, *account), "registered")
        self.assertEqual(registration_event(bad, *account), "failed")
        self.assertEqual(registration_event(bad.replace("401 Unauthorized", "Register: timeout"), *account), "failed")
        for text in (good.replace("alice", "bob"), good.replace("1 binding", "0 bindings"),
                     good.replace("10.89.0.1", "10.89.0.11"), "SIP/2.0 200 OK", "baresip is ready."):
            self.assertIsNone(registration_event(text, *account))
