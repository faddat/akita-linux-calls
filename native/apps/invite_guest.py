# SPDX-License-Identifier: GPL-2.0-only
"""Run as handset inside one portrait preview guest. No desktop actions or clipboard."""
import base64
import os
from pathlib import Path
import re
import sys


def require(condition):
    if not condition:
        raise ValueError


def endpoint(invite, number):
    """GTK requests a dynamic port. Only accept the assigned direct LAN address."""
    require(number in (1, 2) and re.fullmatch(r"mm1\.[A-Za-z0-9_-]{72}", invite))
    raw = base64.urlsafe_b64decode(invite[4:])
    require(len(raw) == 54 and raw[32:36] == bytes((10, 77, 0, number)))
    port = int.from_bytes(raw[36:38], "big")
    require(port != 0)
    return raw[:32].hex(), f"10.77.0.{number}:{port}"


def check_process(app):
    pid = app.get_process_id()
    require(isinstance(pid, int) and pid > 1)
    process = Path("/proc") / str(pid)
    require(process.stat().st_uid == os.geteuid() == 1000)
    require((process / "exe").samefile("/usr/bin/python3"))
    args = (process / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
    require(args[-1] == b"/usr/local/lib/akita/mm-chat/app.py")
    require(args[1:-1] in ([b"-I", b"-B"], [b"-B", b"-I"], [b"-IB"], [b"-BI"]))


def children(node):
    count = node.get_child_count()
    require(0 <= count <= 256)
    return [node.get_child_at_index(i) for i in range(count)]


def transfer(desktop, number, incoming):
    app, = [child for child in children(desktop) if child.get_name() == "app.py"]
    check_process(app)
    nodes = [app]
    for node in nodes:
        nodes.extend(children(node))
        require(len(nodes) <= 256)
    labels = [node.get_name() for node in nodes if node.get_role_name() == "label"]
    require(all(labels.count(name) == 1 for name in ("Local network", "Your invite", "Your ID")))
    invite, = [name for name in labels if name and name.startswith("mm1.")]
    identity, address = endpoint(invite, number)
    require(labels.count("Sharing on " + address) == 1)
    require(sum("".join((s or "").split()) == identity for s in labels) == 1)
    field, = [node for node in nodes if node.get_role_name() in ("text", "entry")
              and node.get_name() == "Friend’s invite"]
    if number == 1:
        require(incoming == "")
        return invite
    require(endpoint(incoming, 1)[0] != identity)
    check_process(app)
    # Nothing activates the field or any buttons. Even whitespace belongs to the tester.
    require(field.get_character_count() == 0 and field.get_text(0, -1) == "")
    require(field.set_text_contents(incoming))
    require(field.get_text(0, -1) == incoming)
    return "COPIED"


def main():
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi

    number = int(sys.argv[1])
    incoming = sys.stdin.buffer.read(77).decode("ascii")
    result = transfer(Atspi.get_desktop(0), number, incoming)
    sys.stdout.buffer.write(result.encode("ascii"))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # The protocol returns only a validated private invite or a fixed acknowledgement.
        raise SystemExit(1) from None
