#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Passively inspect USB-host USB Audio duplex topology; never opens audio."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


CARD_RE = re.compile(r"^card([0-9]+)$")
PCM_RE = re.compile(r"^pcmC([0-9]+)D([0-9]+)([cp])$")
USB_BUS_RE = re.compile(r"^usb[0-9]+$")
USB_DEVICE_RE = re.compile(r"^[0-9]+-[0-9]+(?:\.[0-9]+)*$")
USB_INTERFACE_RE = re.compile(r"^[0-9]+-[0-9]+(?:\.[0-9]+)*:[0-9]+\.[0-9]+$")


def _entries(directory: Path) -> tuple[Path, ...]:
    try:
        return tuple(directory.iterdir())
    except (FileNotFoundError, NotADirectoryError, PermissionError, OSError):
        return ()


def _text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="ascii").strip().lower()
    except (FileNotFoundError, NotADirectoryError, PermissionError, OSError,
            UnicodeError):
        return None


def _usb_topology(sys_root: Path, device_link: Path) -> tuple[str, str] | None:
    """Return physical USB-device and root-hub paths for a USB Audio card."""
    try:
        target = device_link.resolve(strict=True)
        devices_root = (sys_root / "devices").resolve(strict=True)
        target.relative_to(devices_root)
    except (FileNotFoundError, OSError, RuntimeError, ValueError):
        return None

    interface = next((parent for parent in (target, *target.parents)
                      if USB_INTERFACE_RE.fullmatch(parent.name)
                      and _text(parent / "bInterfaceClass") == "01"), None)
    if interface is None:
        return None
    usb_device = interface.parent
    if not USB_DEVICE_RE.fullmatch(usb_device.name):
        return None

    root_hub = next((parent for parent in usb_device.parents
                     if USB_BUS_RE.fullmatch(parent.name)
                     and _text(parent / "bDeviceClass") == "09"
                     and _text(parent / "devnum") == "1"), None)
    if root_hub is None:
        return None
    return str(usb_device), str(root_hub)


def _roles(sys_root: Path) -> tuple[str, ...]:
    """Read data-role state only; never writes a role or Type-C attribute."""
    values: set[str] = set()
    for path in _entries(sys_root / "class" / "usb_role"):
        value = _text(path / "role")
        if value in {"host", "device", "none"}:
            values.add(value)
    for path in _entries(sys_root / "class" / "typec"):
        value = _text(path / "data_role")
        if value is None:
            continue
        active = re.search(r"\[([^]]+)\]", value)
        role = active.group(1) if active else value
        if role in {"host", "device"}:
            values.add(role)
    return tuple(sorted(values))


def inspect_tree(sys_root: Path = Path("/sys"),
                 dev_root: Path = Path("/dev")) -> dict:
    """Check observed USB Audio host topology and duplex ALSA nodes by presence.

    Reads USB interface class, USB root-hub class and role state, ALSA sysfs
    PCM entries, and the existence of corresponding /dev/snd PCM nodes. It
    does not read USB vendor/product IDs, PCM data, mixer controls, PipeWire
    defaults, or application state; it does not open any audio device.
    """
    sound = sys_root / "class" / "sound"
    device_pcm: dict[str, dict[str, set[tuple[str, str, bool]]]] = {}
    usb_audio_interfaces: set[str] = set()
    host_roots: set[str] = set()

    for card in _entries(sound):
        card_match = CARD_RE.fullmatch(card.name)
        if not card_match:
            continue
        topology = _usb_topology(sys_root, card / "device")
        if topology is None:
            continue
        physical_device, root_hub = topology
        usb_audio_interfaces.add(physical_device)
        host_roots.add(root_hub)
        by_direction = device_pcm.setdefault(physical_device,
                                             {"capture": set(), "playback": set()})
        card_number = card_match.group(1)
        for pcm in _entries(sound):
            match = PCM_RE.fullmatch(pcm.name)
            if not match or match.group(1) != card_number:
                continue
            direction = "capture" if match.group(3) == "c" else "playback"
            pcm_device = match.group(2)
            node = dev_root / "snd" / f"pcmC{card_number}D{pcm_device}{match.group(3)}"
            by_direction[direction].add((card_number, pcm_device, node.exists()))

    duplex: list[tuple[int, int]] = []
    for directions in device_pcm.values():
        capture_nodes = sum(node_exists for _, _, node_exists in directions["capture"])
        playback_nodes = sum(node_exists for _, _, node_exists in directions["playback"])
        if capture_nodes and playback_nodes:
            duplex.append((capture_nodes, playback_nodes))

    roles = _roles(sys_root)
    topology_verified = bool(usb_audio_interfaces and host_roots)
    roles_allow_host = not roles or "host" in roles and "device" not in roles
    duplex_route = bool(duplex)
    ready = topology_verified and roles_allow_host and duplex_route
    return {
        "usb_host_audio_topology_verified": topology_verified,
        "duplex_pcm_nodes_present_on_same_usb_device": duplex_route,
        "duplex_device_count": len(duplex),
        "capture_pcm_node_count": sum(pair[0] for pair in duplex),
        "playback_pcm_node_count": sum(pair[1] for pair in duplex),
        "observed_data_roles": list(roles),
        "host_headset_audio_ready": ready,
        "pipewire_or_call_app_route": "not_inspected",
        "pcm_streams_opened": False,
        "mixer_controls_read_or_written": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sys-root", type=Path, default=Path("/sys"))
    parser.add_argument("--dev-root", type=Path, default=Path("/dev"))
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args()
    result = inspect_tree(args.sys_root, args.dev_root)
    if args.json:
        print(json.dumps(result, sort_keys=True))
    else:
        print(f"USB host audio topology verified: {'yes' if result['usb_host_audio_topology_verified'] else 'no'}")
        print(f"Duplex USB audio PCM nodes present: {'yes' if result['duplex_pcm_nodes_present_on_same_usb_device'] else 'no'}")
        print(f"Headset audio ready: {'yes' if result['host_headset_audio_ready'] else 'no'}")
        print(f"PipeWire/call app route: {result['pipewire_or_call_app_route']}")
        print("No PCM streams or mixer controls were opened/read/written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
