#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Capture a lab guest's screen, tap its virtual tablet or stop that guest."""
import argparse
import json
from pathlib import Path
import socket
import struct
import tempfile
import time


def request(stream, command, **arguments):
    message = {"execute": command, "arguments": arguments}
    stream.write(json.dumps(message).encode() + b"\n")
    while True:
        data = json.loads(stream.readline())
        if "error" in data:
            raise RuntimeError(data["error"])
        if "return" in data:
            return data["return"]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("guest", choices=("one", "two"))
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--screenshot", type=Path, help="Fresh PNG output file")
    mode.add_argument("--tap", nargs=2, type=int, metavar=("X", "Y"), help="Pixel coordinates on the current virtual display")
    mode.add_argument("--quit", action="store_true", help="End volatile guest and lose unsaved data")
    args = cli.parse_args()
    guest = args.folder / args.guest
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.settimeout(5)
        sock.connect(str(guest / "qmp.sock"))
        with sock.makefile("rwb", buffering=0) as stream:
            if "QMP" not in json.loads(stream.readline()):
                raise ValueError("Expected QEMU socket")
            request(stream, "qmp_capabilities")
            if args.quit:
                request(stream, "quit")
            elif args.tap:
                x, y = args.tap
                with tempfile.TemporaryDirectory(dir=guest) as tmp:
                    frame = (Path(tmp) / "frame.png").resolve()
                    request(stream, "screendump", filename=str(frame), format="png")
                    with frame.open("rb") as png:
                        width, height = struct.unpack(">II", png.read(24)[16:24])
                if not 0 <= x < width or not 0 <= y < height:
                    cli.error(f"Tap outside {width}x{height}")
                events = [{"type": "abs", "data": {"axis": a, "value": v}}
                          for a, v in (("x", x * 32767 // (width-1)), ("y", y * 32767 // (height-1)))]
                # Let the compositor move the pointer before pressing. Preserve a
                # real press across USB polling intervals, even on a busy guest.
                request(stream, "input-send-event", events=events)
                time.sleep(0.07)
                for down in (True, False):
                    button = {"type": "btn", "data": {"button": "left", "down": down}}
                    request(stream, "input-send-event", events=[button])
                    if down:
                        time.sleep(0.1)
            else:
                if args.screenshot.exists() or args.screenshot.is_symlink():
                    cli.error("Output already exists")
                request(stream, "screendump", filename=str(args.screenshot.resolve()), format="png")


if __name__ == "__main__":
    main()
