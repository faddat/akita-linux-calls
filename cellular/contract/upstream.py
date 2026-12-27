# SPDX-License-Identifier: GPL-2.0-only
"""Look for new Zuma modem source declarations in an extracted kernel.

A review aid for the known source layout, independent of the pinned model.
It never executes code, compiles a tree or establishes device support.
"""

import argparse
from pathlib import Path
import re

DRIVERS = (
    ("CP host", "cp", "pci/controller/dwc/pcie-gs201-cp.c", "pci/google,gs201-pcie-cp.yaml"),
    ("two-lane PHY", "gen3x2-phy", "phy/samsung/phy-zuma-pcie.c", "phy/google,zuma-pcie-phy.yaml"),
)
DTS = "arch/arm64/boot/dts/exynos/google"


def read(root, path):
    source = root / path
    if not source.is_file():
        raise ValueError("missing regular source file")
    return source.read_text()


def uncomment(source):
    # Keep string literals, including the compatible values.
    return re.sub(r'("(?:[^"\\]|\\.)*")|/\*.*?\*/|//[^\n]*', r"\1", source, flags=re.S)


def match_data(source):
    """Read plain .compatible/.data pairs in the registered match table only."""
    code = uncomment(source)
    (name,) = re.findall(r"\.of_match_table\s*=\s*(\w+)\s*,", code)
    (table,) = re.findall(
        rf"struct\s+of_device_id\s+{name}\s*\[\]\s*=\s*\{{(.*?)\}}\s*;", code, re.S
    )
    if "#" in table:
        raise ValueError("conditional table needs manual review")
    entries = re.findall(r'\.compatible\s*=\s*"([^"]+)"\s*,\s*\.data\s*=\s*&(\w+)', table)
    if (
        not entries
        or len(entries) != table.count(".compatible")
        or len(entries) != len(dict(entries))
    ):
        raise ValueError("unknown match table format")
    return dict(entries)


def review(kernel: Path):
    findings = []
    for label, suffix, driver, schema in DRIVERS:
        entries = match_data(read(kernel, "drivers/" + driver))
        native = "google,zuma-pcie-" + suffix
        if native not in entries:
            findings.append(f"{label} lacks a native Zuma match")
        elif list(entries.values()).count(entries[native]) > 1:
            findings.append(f"{label} shares another match's data and needs equivalence review")
        binding = read(kernel, "Documentation/devicetree/bindings/" + schema)
        # A schema may mention the name in prose or an example. Look only
        # for a const or enum list item under properties.compatible.
        (section,) = re.findall(r"^  compatible:\s*\n((?:    [^\n]*\n)+)", binding, re.M)
        if not re.search(rf"^ +(?:- +)?(?:const: +)?{re.escape(native)} *$", section, re.M):
            findings.append(f"{label} binding lacks the Zuma identifier")

    soc = uncomment(read(kernel, f"{DTS}/zuma.dtsi"))
    board = uncomment(read(kernel, f"{DTS}/zuma-akita.dts"))
    for source, label, compatible in (
        (soc, "Zuma CP host", "google,zuma-pcie-cp"),
        (soc, "Zuma two-lane PHY", "google,zuma-pcie-gen3x2-phy"),
        (board, "Akita modem", "samsung,s5300-modem"),
        (board, "Akita CPIF", "samsung,exynos-cp"),
        (board, "Akita shared memory", "samsung,exynos-cp-shmem"),
    ):
        if not re.search(rf'\bcompatible\s*=\s*"{re.escape(compatible)}"', source):
            findings.append(f"{label} declaration absent from the expected DTS source")
    return findings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", type=Path, required=True)
    args = parser.parse_args()
    try:
        findings = review(args.kernel)
    except (ValueError, OSError):
        print("Unrecognized or incomplete source layout. Manual review required.")
        return 2
    for item in findings:
        print("- " + item)
    print(
        "Source indicators only. Review the bindings, compiled DTB, DMA and power behavior separately."
    )
    return int(bool(findings))


if __name__ == "__main__":
    raise SystemExit(main())
