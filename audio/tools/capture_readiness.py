# SPDX-License-Identifier: GPL-2.0-only
"""Passively check the Akita two-link EP1 capture layout. Never open ALSA devices."""

import argparse
import json
import os
from os import lstat
from pathlib import Path
import re
import stat
from struct import pack

if __package__:
    from .alsa_readiness import TARGET_CARD_ID
else:
    from alsa_readiness import TARGET_CARD_ID


# PR #313 at ed41cf3c, aoc_alsa_drv.c, built with SOC_GS201 and without
# SOC_ZUMA. The driver waits for all of these, including playback services.
SERVICES = (
    "audio_output_control",
    "audio_input_control",
    *(f"audio_playback{i}" for i in range(7)),
    "audio_haptics",
    *(f"audio_capture{i}" for i in range(4)),
    "ultrasonic_capture",
    "audio_voip_rx",
    "audio_voip_tx",
    *(f"audio_incall_pb_{i}" for i in range(3)),
    *(f"audio_incall_cap_{i}" for i in range(3)),
    "decoder_eof",
    "audio_raw",
    "audio_hifiin",
    "audio_hifiout",
    "audio_android_aec",
    "audio_ultrasonic",
    "audio_immersive",
    "audio_capture_inject",
    "audio_hotword_tap",
)
CARD = "sound-aoc-capture"
AOC = "soc@0/aoc@154b0000"
PMIC = "firmware/power-management/pmic-2"
USI = "soc@0/usi@111c00c0"
MAILBOXES = [f"soc@0/mailbox@{a}" for a in ("15200000", "15220000", "15240000")]
PROVIDERS = {
    "google,gsa": "soc@0/gsa@16490000",
    "google,sysmmu": "soc@0/sysmmu@19090000",
    "memory-region": "reserved-memory/aoc@94000000",
    "sensor-1v8-supply": PMIC + "/regulators/ldo7s",
    "sensor-3v3-supply": PMIC + "/regulators/ldo5s",
}
LINKS = {
    "fe-ep1-tx-dai-link": ("EP1 capture", 0x40000000),
    "be-internal-mic-tx-dai-link": ("INTERNAL_MIC_TX Capture", 0xC000000A),
}


def _require(condition):
    if not condition:
        raise ValueError("Evidence missing or inconsistent")


def _read(path):
    # Only regular sysfs properties and procfs metadata. Never read /dev,
    # a service payload, an AoC memory window, debugfs or mixer controls.
    _require(stat.S_ISREG(path.lstat().st_mode))
    _require(path.resolve(strict=True) == path)
    with path.open("rb") as stream:
        value = stream.read(4097)
    _require(len(value) <= 4096)
    return value


def _children(node):
    return {p.name for p in node.iterdir() if p.is_dir()}


def _phandle(node):
    value = _read(node / "phandle")
    _require(len(value) == 4 and value not in (bytes(4), b"\xff" * 4))
    return value


def _enabled(node):
    _require(node.is_dir())
    try:
        return _read(node / "status") in (b"okay\0", b"ok\0")
    except FileNotFoundError:
        return node.is_dir()  # DT defaults to enabled if status is absent.


def _check_card(dt):
    card = dt / CARD
    _require(
        _read(card / "compatible") == b"google,akita-aoc-sound\0google,zuma-aoc-sound\0"
    )
    _require(_read(card / "model") == b"google,akita-aoc-capture-snd-card\0")
    _require(_children(card) == set(LINKS))
    for name, (label, port) in LINKS.items():
        link = card / name
        _require(_children(link) == {"cpu"} and not _children(link / "cpu"))
        _require(_enabled(link) and _enabled(link / "cpu"))
        _require(_read(link / "link-name") == label.encode() + b"\0")
        _require(_read(link / "cpu/sound-dai") == _phandle(dt / AOC) + pack(">I", port))


def _check_dependencies(dt):
    aoc = dt / AOC
    _require(_read(aoc / "compatible") == b"google,zuma-aoc\0")
    _require(_read(aoc / "#sound-dai-cells") == pack(">I", 1))
    _require(_read(aoc / "google,board-id") == pack(">I", 0x40402))
    _require(_read(aoc / "google,board-rev") == pack(">I", 0x10000))
    _require(_read(dt / "trusty/compatible") == b"android,trusty-smc-v1\0")
    _require(_read(dt / PMIC / "compatible") == b"samsung,s2mpg15-pmic\0")
    _require(_read(dt / PROVIDERS["google,gsa"] / "compatible") == b"google,zuma-gsa\0")
    _require(
        _read(dt / PROVIDERS["google,sysmmu"] / "compatible")
        == b"google,zuma-aoc-sysmmu\0"
    )
    handles = {p: _phandle(dt / p) for p in (AOC, *PROVIDERS.values(), *MAILBOXES)}
    _require(len(set(handles.values())) == len(handles))
    for prop, node in PROVIDERS.items():
        _require(_read(aoc / prop) == handles[node])
    for mailbox in MAILBOXES:
        _require(_read(dt / mailbox / "compatible") == b"google,zuma-aoc-mbox\0")
        _require(_read(dt / mailbox / "#mbox-cells") == pack(">I", 1))
    expected = b"".join(
        handles[p] + pack(">I", i) for p in MAILBOXES for i in range(16)
    )
    _require(_read(aoc / "mboxes") == expected)


def _target(sys, link):
    _require(link.is_symlink())
    target = link.resolve(strict=True)
    target.relative_to(sys / "devices")
    return target


def _bound(link, expected):
    return (
        link.is_symlink()
        and expected.is_dir()
        and link.resolve(strict=True) == expected
    )


def _no_faults(device):
    return all(
        _read(device / key).strip() == b"0"
        for key in ("restart_count", "coredump_count")
    )


def _service_count(sys, aoc):
    bus = sys / "bus/aoc"
    count = 0
    for name in SERVICES:
        link = bus / "devices" / name
        if link.is_symlink() and _target(sys, link) == aoc / name:
            if _bound(link / "driver", bus / "drivers/aoc_alsa"):
                count += 1
    return count


def _find_card(sys, dt):
    sound = sys / "class/sound"
    candidates = []
    for entry in sound.iterdir():
        if re.fullmatch(r"card[0-9]+", entry.name):
            card = _target(sys, entry)
            if _read(card / "id").strip() == TARGET_CARD_ID.encode():
                _require(card.name == entry.name)
                candidates.append(card)
    _require(len(candidates) == 1)
    card = candidates[0]
    parent = _target(sys, card / "device")
    _require(card.parent.parent == parent)
    _require(_bound(parent / "of_node", dt / CARD))
    _require(
        _bound(parent / "driver", sys / "bus/platform/drivers/google-aoc-snd-card")
    )
    return card


def _check_devices(sys, snd, card):
    number = card.name[4:]
    pcm = f"pcmC{number}D8c"
    sound = sys / "class/sound"
    numbers = set()
    for directory in (sound, snd):
        _require(
            {p.name for p in directory.iterdir() if p.name.startswith(f"pcmC{number}D")}
            == {pcm}
        )
    for name in (pcm, f"controlC{number}"):
        _require(_target(sys, sound / name) == card / name)
        info = lstat(snd / name)
        _require(stat.S_ISCHR(info.st_mode))
        dev = f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
        _require(_read(card / name / "dev").strip() == dev.encode())
        numbers.add(info.st_rdev)
    _require(len(numbers) == 2)


def _check_pcm_info(proc, card):
    data = _read(proc / "asound" / card.name / "pcm8c/info").decode("ascii")
    # ASoC appends " (*)" to the stream name for a dynamic front end.
    for key, value in (
        ("card", card.name[4:]),
        ("device", "8"),
        ("stream", "CAPTURE"),
        ("id", "EP1 capture (*)"),
    ):
        _require(re.findall(rf"^{key}: (.*)$", data, re.MULTILINE) == [value])


def inspect_tree(root: Path) -> dict:
    """Stop on the first missing check. A match proves only observed topology."""
    result = {
        "capture_layout_observed": False,
        "audio_services_required": len(SERVICES),
        "audio_services_bound": None,
        "pcm_opened": False,
        "microphone_signal_verified": False,
        "speaker_safety_verified": False,
    }
    stage = "akita_board"
    try:
        root = root.resolve(strict=True)
        sys = root / "sys"
        dt = sys / "firmware/devicetree/base"
        _require(_read(dt / "compatible") == b"google,zuma-akita\0google,zuma\0")
        stage = "capture_only_card"
        _check_card(dt)
        stage = "speaker_path_excluded"
        _require("sound-aoc" not in _children(dt))
        spi = dt / USI / "spi@111c0000"
        _require(not _children(spi))
        for device in (dt / USI, spi):
            _require(_read(device / "status") == b"disabled\0")
        stage = "aoc_dependencies"
        _check_dependencies(dt)
        stage = "device_tree_enabled"
        nodes = [CARD, AOC, PMIC, "trusty", *MAILBOXES, *PROVIDERS.values()]
        _require(all(_enabled(dt / name) for name in nodes))
        stage = "aoc_binding"
        platform = sys / "bus/platform"
        aoc = _target(sys, platform / "devices/154b0000.aoc")
        _require(_bound(aoc / "of_node", dt / AOC))
        _require(_bound(aoc / "driver", platform / "drivers/aoc"))
        stage = "aoc_fault_counters"
        _require(_no_faults(aoc))
        stage = "audio_service_bindings"
        result["audio_services_bound"] = _service_count(sys, aoc)
        _require(result["audio_services_bound"] == len(SERVICES))
        stage = "alsa_card_identity"
        card = _find_card(sys, dt)
        stage = "pcm8_capture_only"
        _check_devices(sys, root / "dev/snd", card)
        stage = "ep1_stream_identity"
        _check_pcm_info(root / "proc", card)
        stage = "aoc_fault_counters"
        _require(_no_faults(aoc))
    except (OSError, ValueError, RuntimeError):
        result["blocked_at"] = stage
    else:
        result["blocked_at"] = None
        result["capture_layout_observed"] = True
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, required=True, help="Root containing sys, proc and dev"
    )
    report = inspect_tree(parser.parse_args().root)
    print(json.dumps(report, sort_keys=True))
    return 0 if report["capture_layout_observed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
