#!/usr/bin/env python3
"""Read-only structural audit for a candidate akita modem policy provider.

This checks source-package declarations and staged vendor policy files only.
It never sources a PKGBUILD, runs a package script, or declares operational
modem readiness.
"""

from __future__ import annotations

import argparse
import re
import shlex
from dataclasses import dataclass
from pathlib import Path


EXPECTED_PACKAGE = "omamobile-device-akita"
EXPECTED_CODENAME = "akita"
REQUIRED_PROVIDES = {
    "omamobile-modem-policy",
    "omamobile-sitd-policy",
}
PRIOR_BOARD_NAMES = {
    "achilles6", "cheetah", "dodge", "felix", "gta7litewifi", "husky",
    "lynx", "mustang", "oriole", "panther", "r8q", "rango", "raven", "tegu",
}
PLACEHOLDER = re.compile(
    r"\b(?:todo|placeholder|not implemented|stub only|example only)\b|"
    r"/usr/bin/true(?:\s|$)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Audit:
    blockers: tuple[str, ...]
    package: str | None
    codename: str | None
    provides: frozenset[str]
    modem_files: tuple[str, ...]
    sitd_files: tuple[str, ...]
    enabled_modem_links: tuple[str, ...]

    @property
    def static_contract_present(self) -> bool:
        return not self.blockers


def _assignment(text: str, name: str) -> str | None:
    match = re.search(rf"(?m)^\s*{re.escape(name)}=([^\s#]+)\s*(?:#.*)?$", text)
    if not match:
        return None
    return match.group(1).strip('"\'')


def _array(text: str, name: str) -> frozenset[str]:
    match = re.search(rf"(?ms)^\s*{re.escape(name)}=\((.*?)\)", text)
    if not match:
        return frozenset()
    body = re.sub(r"(?m)#.*$", "", match.group(1))
    try:
        return frozenset(shlex.split(body, comments=False, posix=True))
    except ValueError:
        return frozenset()


def _source_files(root: Path) -> list[Path]:
    vendor = root / "vendor"
    if not vendor.is_dir():
        return []
    return sorted(p for p in vendor.rglob("*") if p.is_file())


def _read_text(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def _has_policy_content(text: str) -> bool:
    return any(
        line.strip() and not line.lstrip().startswith(("#", ";"))
        for line in text.splitlines()
    )


def audit(root: Path) -> Audit:
    blockers: list[str] = []
    build_file = root / "PKGBUILD"
    device_file = root / "device.conf"
    if not build_file.is_file():
        return Audit(("missing PKGBUILD",), None, None, frozenset(), (), (), ())

    build_text = _read_text(build_file)
    package = _assignment(build_text, "pkgname")
    provides = _array(build_text, "provides")
    codename = _assignment(_read_text(device_file), "CODENAME") if device_file.is_file() else None

    if package != EXPECTED_PACKAGE:
        blockers.append(f"provider package is {package or 'undeclared'}, expected {EXPECTED_PACKAGE}")
    if codename != EXPECTED_CODENAME:
        blockers.append(f"device identity is {codename or 'undeclared'}, expected akita")
    missing = sorted(REQUIRED_PROVIDES - provides)
    if missing:
        blockers.append("PKGBUILD does not provide: " + ", ".join(missing))

    files = _source_files(root)
    vendor_root = root / "vendor"
    modem_files: list[str] = []
    sitd_files: list[str] = []
    for path in files:
        rel = path.relative_to(root).as_posix()
        path_text = rel.lower()
        content = _read_text(path)
        content_lower = content.lower()
        if ("modem" in path_text or "cpif" in path_text) and _has_policy_content(content):
            modem_files.append(rel)
        if ("sitd" in path_text or "omamobile-sitd" in content_lower) and _has_policy_content(content):
            sitd_files.append(rel)
        if any(board in path_text.split("/") for board in PRIOR_BOARD_NAMES):
            blockers.append(f"prior-board name in policy payload path: {rel}")
        mentioned = sorted(board for board in PRIOR_BOARD_NAMES if re.search(rf"\b{board}\b", content_lower))
        if mentioned and ("modem" in path_text or "sitd" in path_text or "cpif" in path_text):
            blockers.append(f"prior-board identity in policy payload {rel}: {', '.join(mentioned)}")
        if ("modem" in path_text or "sitd" in path_text or "cpif" in path_text) and PLACEHOLDER.search(content):
            blockers.append(f"placeholder marker in policy payload: {rel}")

    if not modem_files:
        blockers.append("no modem-specific vendor policy payload is present")
    if not sitd_files:
        blockers.append("no SITD-specific vendor policy payload is present")

    enabled: list[str] = []
    for path in vendor_root.rglob("*"):
        if not path.is_symlink():
            continue
        rel = path.relative_to(vendor_root).as_posix()
        if ".wants/" not in rel and ".requires/" not in rel:
            continue
        target = path.name + " " + str(path.readlink())
        if re.search(r"omamobile-(?:modem|sitd)(?:[-.]|$)|modem-boot", target):
            enabled.append(path.relative_to(root).as_posix())
    if enabled:
        blockers.append("modem or SITD unit is linked into a default wants/requires target")

    return Audit(
        tuple(dict.fromkeys(blockers)), package, codename, provides,
        tuple(modem_files), tuple(sitd_files), tuple(enabled),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package_source", type=Path, help="extracted device package source directory")
    args = parser.parse_args()
    result = audit(args.package_source)
    if result.blockers:
        print("BLOCKED: akita modem policy source contract is incomplete")
        for item in result.blockers:
            print(f"- {item}")
        print("Operational readiness remains unproven.")
        return 1
    print("STATIC CONTRACT CHECKS PASS; operational readiness remains unproven.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
