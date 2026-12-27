#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Prompt privately for a new per-boot PIN and start Phosh in a fresh QEMU guest."""
import argparse
import getpass
import os
from pathlib import Path
import re
import subprocess
import sys
import warnings

VIRTUAL = "/usr/local/bin/akita-start-seat --virtual"
AKITA = "/usr/local/bin/akita-start-seat --akita"


def prompt():
    if not sys.stdin.isatty():
        raise ValueError("Use an interactive terminal for the new lab PIN")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            pin = getpass.getpass("New temporary 8–12 digit PIN for the lab only. Never reuse a device PIN. ")
            if not re.fullmatch("[0-9]{8,12}", pin):
                raise ValueError("Expected 8 to 12 decimal digits")
            if getpass.getpass("Repeat the temporary PIN. ") != pin:
                raise ValueError("PINs differ")
        except (getpass.GetPassWarning, EOFError) as exc:
            raise ValueError("Cannot read a PIN privately in this terminal") from exc
    return (pin + "\n").encode("ascii")


def check_started(result):
    if result.returncode or result.stdout.strip() != b"AKITA_PHOSH_STARTED":
        raise RuntimeError("No Phosh startup acknowledgement. Inspect the guest before retrying.")
    print("Phosh started. Confirm the lock screen, swipe up, enter the temporary PIN and tap the handset.")


def main():
    import lab
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("guest", choices=lab.NAMES)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        folder = args.folder.resolve(strict=True)
        lab.require_private(folder)
        os.chdir(folder)
        if not Path(args.guest, "qmp.sock").is_socket():
            raise ValueError("Start the pair with --portrait and without --mobile first")
        lab.ssh_config(folder)
        check_started(lab.ssh(args.guest, [VIRTUAL], input=prompt(), timeout=100))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"Stopped. {exc}") from exc


if __name__ == "__main__":
    main()
