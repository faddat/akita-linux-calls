#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check Iroh audio cleanup after loss of the QEMU private link."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import time

from echo import AUDIO_READY, call
from lab import NAMES, require_private, ssh_config
from lab_call import CLOSED, expect, remote
from wire import FLAG, REPORT, SECOND, private

ACTIVE = 'test -d /run/akita-iroh; pgrep -x akita-iroh >/dev/null'
DIRECTIONS = ("one_to_two", "two_to_one")


def report(disconnected):
    end = time.monotonic() + 3
    while True:
        private(REPORT, stat.S_ISREG)
        data = json.loads(REPORT.read_text())
        if data["state"] != "active":
            raise RuntimeError("Link helper is not active")
        if data["blackout"] is disconnected:
            return data
        if time.monotonic() >= end:
            raise RuntimeError("Link did not change state")
        time.sleep(0.08)


@contextmanager
def outage():
    before = report(False)
    with FLAG.open("xb") as handle:
        identity = os.fstat(handle.fileno())
    try:
        report(True)
        yield
        after = report(True)
        for direction in DIRECTIONS:
            if after[direction]["blackout"] <= before[direction]["blackout"]:
                raise RuntimeError(f"No loss during blackout for {direction}")
    finally:
        if os.path.samestat(identity, FLAG.lstat()):
            FLAG.unlink()
    report(False)


def run():
    for name in NAMES:
        remote(name, ACTIVE)
    with call():
        for name in NAMES:
            remote(name, AUDIO_READY)
        with outage():
            time.sleep(2)
            for name in NAMES:
                remote(name, AUDIO_READY)
        time.sleep(4)
        for name in NAMES:
            remote(name, AUDIO_READY)
        print("Call stayed active across brief loss. Starting full outage.", flush=True)
        start = time.monotonic()

        def check_closed(name):
            expect(name, "idle", 15)
            remote(name, CLOSED)
            return round(time.monotonic() - start, 2)

        with outage(), ThreadPoolExecutor(max_workers=2) as pool:
            seconds = dict(zip(NAMES, pool.map(check_closed, NAMES)))
        print("Observed idle with loopback streams closed after seconds", seconds)
    for name in NAMES:
        remote(name, ACTIVE)
    print("Link restored. Run the speech check again to test manual redial.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    lab = args.lab.resolve(strict=True)
    require_private(lab)
    os.chdir(lab)
    if not all((Path(n) / "qmp.sock").is_socket() for n in NAMES):
        parser.error("Start both QEMU guests first")
    private(SECOND, stat.S_ISSOCK)
    if os.path.lexists(FLAG):
        parser.error("Refusing a pre-existing blackout flag")
    report(False)
    ssh_config(lab)
    run()


if __name__ == "__main__":
    main()
