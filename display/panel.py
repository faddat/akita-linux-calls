#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Read one non-unique panel model token from the connected Android boot command line."""
import argparse
import re
import subprocess

# Filter on the device. The complete command line can contain unique device identifiers.
FILTER = (r"""tr ' ' '\n' < /proc/cmdline | """
          r"""grep -Eo '^exynos_drm[.]panel_name=google-ak3[ab]([.][0-9a-fA-F]{6})?$'""")


def parse(data):
    match = re.fullmatch(rb"exynos_drm[.]panel_name=(google-ak3[ab](?:[.][0-9a-fA-F]{6})?)(?:\r?\n)?", data)
    if not match:
        raise ValueError("Missing, unrecognized or ambiguous panel name")
    return match[1].decode("ascii").lower()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--read-android-panel", action="store_true", required=True,
                     help="Use the authorized USB ADB shell for the panel token only")
    cli.parse_args()
    try:
        result = subprocess.run(["adb", "-d", "shell", FILTER], stdin=subprocess.DEVNULL, capture_output=True,
                                check=True, timeout=8)
        label = parse(result.stdout)
    except (OSError, subprocess.SubprocessError, ValueError):
        cli.error("Cannot verify an unambiguous panel model from the Android USB shell")
    print("Reported panel", label)
    if label != "google-ak3b.80801e":
        raise SystemExit("Does not exactly match the AK3B reference. Do not assume display-driver compatibility.")
    print("Matches the AK3B reference label. Panel probing and display handoff remain unverified.")


if __name__ == "__main__":
    main()
