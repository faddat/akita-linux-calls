#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Exercise two compact Manjaro touchscreens over a private QEMU link."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact import preview  # noqa: E402
from compact.desk import check_mac as desk  # noqa: E402


# The reader can only report the presence and position of these labels.
# Its output never supplies a tap coordinate, command, file name or log line.
LABELS = frozenset("""
    exchange preview invites exchanged tap connect connected delivered
    green river blue ocean on call test frames received silent
""".split())


def labels(tsv):
    seen = {}
    for line in tsv.decode(errors="replace").splitlines():
        cols = line.split("\t", 11)
        if len(cols) != 12 or cols[0] != "5":
            continue
        word = cols[11].strip(" •():-.,'\"⚬·?<>;!").lower()
        if word not in LABELS:
            continue
        try:
            x, y, w, h = map(int, cols[6:10])
        except ValueError:
            continue
        if 0 <= x < x + w <= 1080 and 0 <= y < y + h <= 2400:
            center = (round((x + w / 2) / 3.75), round((y + h / 2) / 3.75))
            seen.setdefault(word, []).append(center)
    return seen


def read(phone, reader):
    frame = phone.monitor.capture(phone.work, ppm=True)
    try:
        if len(frame) != len(desk.HEADER) + 1080 * 2400 * 3 or not frame.startswith(desk.HEADER):
            raise ValueError
        result = subprocess.run(
            [reader, "stdin", "stdout", "-l", "eng", "--psm", "6", "tsv"],
            cwd=phone.work, input=frame, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"LANG": "C", "PATH": os.defpath, "TMPDIR": str(phone.work), "OMP_THREAD_LIMIT": "1"},
            timeout=10, check=True)
        return labels(result.stdout)
    finally:
        frame.clear()


def near(seen, word, x, y, tolerance=10):
    return any(abs(px - x) <= tolerance and abs(py - y) <= tolerance
               for px, py in seen.get(word, ()))


def sharing(seen):
    return (near(seen, "exchange", 101, 225) and near(seen, "invites", 195, 225)
            and near(seen, "connect", 144, 272))


def exchanged(seen):
    # The banner also says Connect. Check the green button separately.
    return (near(seen, "invites", 39, 95) and near(seen, "exchanged", 86, 95)
            and near(seen, "tap", 125, 96))


def delivered(seen, first):
    # Check two different messages on opposite sides, in order, with a
    # receipt immediately below our own. The empty chat also says Delivered.
    for x, y in seen.get("connected", ()):
        if not (35 <= x <= 72 and 76 <= y <= 190):
            continue
        outgoing = y + (43 if first else 78)
        incoming = y + (93 if first else 43)
        own, other = ("green", "river"), ("blue", "ocean")
        if not first:
            own, other = other, own
        if (near(seen, own[0], 219, outgoing) and near(seen, own[1], 251, outgoing)
                and near(seen, "delivered", 244, outgoing + 15)
                and near(seen, other[0], 38, incoming) and near(seen, other[1], 70, incoming)):
            return True
    return False


def receiving(seen):
    return all(near(seen, word, x, 96) for word, x in
               (("on", 31), ("call", 54), ("test", 81), ("frames", 114), ("received", 158)))


def idle(seen):
    return (near(seen, "silent", 40, 110) and near(seen, "preview", 73, 110)
            and near(seen, "connected", 52, 162) and "frames" not in seen)


def expect(phone, reader, match, stage):
    deadline = time.monotonic() + 14
    while time.monotonic() < deadline:
        time.sleep(.5)
        if match(read(phone, reader)):
            return
    raise desk.ScreenTimeout(stage)


def exercise(phones, reader, voice):
    a, b = phones
    for number, phone in enumerate(phones, 1):
        phone.enroll(check_reader=False)
        print(f"Phone {number} enrolled and unlocked.", flush=True)
    for phone in phones:
        phone.tap(35, 111)
        phone.wait_for("start", 2)
        phone.tap(140, 589)
        expect(phone, reader, sharing, "Exchange preview invites")
    for phone in phones:
        phone.tap(141, 225)
    for phone in phones:
        expect(phone, reader, exchanged, "Invites exchanged")
        phone.wait_for("preview connect")
    a.tap(141, 309)
    b.wait_for("request", .7)
    b.tap(195, 590)
    print("Accepted the private preview connection.", flush=True)
    a.reply("green river")
    b.reply("blue ocean")
    expect(a, reader, lambda seen: delivered(seen, True), "first conversation")
    expect(b, reader, lambda seen: delivered(seen, False), "second conversation")
    print("Both screens show the other message and their own delivery receipt.", flush=True)
    if voice:
        a.tap(241, 105)
        b.wait_for("answer", .6)
        b.tap(205, 128)
        for phone in phones:
            expect(phone, reader, receiving, "Test frames received")
        print("Both screens report receiving synthetic call frames.", flush=True)
        b.tap(201, 129)
        expect(a, reader, lambda seen: idle(seen) and delivered(seen, True), "first chat after hangup")
        expect(b, reader, lambda seen: idle(seen) and delivered(seen, False), "second chat after hangup")
        print("The call ended and both conversations stayed on screen.", flush=True)


def run(boot, reader, voice):
    preview.require_private(boot)
    with ExitStack() as stack:
        temp = stack.enter_context(tempfile.TemporaryDirectory(prefix="mm-compact-pair-"))
        work = Path(temp).resolve()
        phones = []
        for number in (1, 2):
            args = preview.command(boot, number, pair=True, headless=True)
            child = subprocess.Popen(args + ["-qmp", "stdio"], cwd=work, bufsize=0,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL)
            stack.callback(child.stdout.close)
            stack.callback(child.stdin.close)
            stack.callback(preview.stop, [child])
            if number == 1:
                preview.wait_for_link(work, child)
            phones.append(desk.Phone(work, desk.mac.Monitor(child), None))
        exercise(phones, reader, voice)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("boot", type=Path, help="Absolute path to the trusted compact virt boot directory")
    parser.add_argument("--silent-calls", action="store_true", help="Test the Call Preview image")
    args = parser.parse_args(argv)
    reader = shutil.which("tesseract")
    if not reader or not os.path.isabs(reader):
        parser.error("Install Tesseract with English data and use an absolute PATH entry")
    if preview.accelerator() == "tcg":
        parser.error("Use an ARM64 Mac with HVF or an ARM64 Linux host with KVM")

    def interrupt(*_):
        raise KeyboardInterrupt

    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGALRM, interrupt)
    signal.alarm(300)
    try:
        print("Starting two isolated virtual phones. No physical devices or live audio.", flush=True)
        run(args.boot, reader, args.silent_calls)
    except desk.ScreenTimeout as error:
        sys.exit(f"Virtual screen timed out at {error}. Check the image and layout.")
    except KeyboardInterrupt:
        sys.exit("Check interrupted or timed out.")
    except Exception:
        # QMP and OCR errors can contain private guest data.
        sys.exit("Check failed. Verify the image, QEMU and Tesseract with English data.")
    finally:
        signal.alarm(0)
    print("Closed both virtual phones.")


if __name__ == "__main__":
    main()
