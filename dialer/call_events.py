# SPDX-License-Identifier: GPL-2.0-only
"""Extract only the state of the selected SIP account. Never display SIP transcripts."""
import re

from backend import ANSI_ESCAPE


def registration_event(line: str, account: str, domain: str) -> str | None:
    event = ANSI_ESCAPE.sub("", line).strip()
    address = re.escape(f"{account}@{domain}")
    if re.fullmatch(address + r": \(prio \d+\) \{\d+/\S+/\S+\} 200 OK .* \[[1-9]\d* bindings?\]", event):
        return "registered"
    if re.match(r"^reg: sip:" + address + r" \(prio \d+\): (?:[3456]\d\d\b|Register:)", event):
        return "failed"
    return None


def mute_event(line: str) -> bool | None:
    """Baresip 3.9 menu replies to /mute. A write to the PTY alone proves nothing."""
    return {"call muted": True, "call un-muted": False}.get(ANSI_ESCAPE.sub("", line).strip())
