# SPDX-License-Identifier: GPL-2.0-only
"""Check a trusted compile-only Akita S5300 DTB against reviewed source files."""

import argparse
from pathlib import Path
import struct

from tree import tree
from . import audit, check_sources, compare_noncoherent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", required=True, type=Path, help="kernel source root")
    parser.add_argument("--omamobile", required=True, type=Path, help="userspace checkout root")
    parser.add_argument("--config", required=True, type=Path, help="generated kernel .config")
    parser.add_argument("--dtb", required=True, type=Path, help="compiled offline candidate")
    parser.add_argument(
        "--compare-noncoherent",
        action="store_true",
        help="also model the write-combine branch in memory on the disabled study only",
    )
    args = parser.parse_args()
    try:
        check_sources(args.kernel, args.omamobile)
    except (ValueError, OSError):
        print("BLOCKED. Reviewed driver or userspace sources missing or changed.")
        return 2
    try:
        if not args.dtb.is_file() or not args.config.is_file():
            raise ValueError
        nodes, config = tree(args.dtb), args.config.read_text()
        report = audit(nodes, config)
    except (IndexError, KeyError, OSError, ValueError, struct.error):
        print("BLOCKED. Invalid Akita tree, channel declaration or configuration input.")
        return 2
    print(
        f"Declared endpoint matches: {report.ports}/5 character ports, {report.rmnet}/30 raw-IP links."
    )
    print("SIT-data selects the interface. NetworkManager leaves rmnet unmanaged.")
    print("MMD reports fixed rmnet0 and does not implement data control at this pin.")
    for item in report.findings:
        print("- " + item)
    if args.compare_noncoherent:
        try:
            model = compare_noncoherent(nodes, config)
        except (ValueError, KeyError, IndexError, struct.error):
            print("Comparison refused outside the disabled study profile.")
            return 2
        print("In-memory write-combine comparison only. Remaining static findings:")
        for item in model.findings:
            print("- " + item)
        print(
            "No output tree. Actual cache behavior, PCIe power management and data remain untested."
        )
    print("Static comparison only. No modem, network or hardware readiness established.")
    return int(bool(report.findings))


if __name__ == "__main__":
    raise SystemExit(main())
