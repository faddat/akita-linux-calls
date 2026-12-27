#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Check the #330 Akita scanout pool against trusted offline DTBs."""
from __future__ import annotations

import argparse
from pathlib import Path
from struct import unpack_from
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tree import nums, refs, string, tree

POOL = "/reserved-memory/display-pool"
SPLASH = "/reserved-memory/splash@fac00000"
DSI = "/soc@0/dsi@19440000"
DECON = "/soc@0/display-controller@19470000"
WINDOW = (0xc4000000, 0xd4000000)
FRAME = (0xfac00000, 0xfac00000 + 1080 * 2400 * 4)
MIB = 1 << 20


def require(ok, description):
    if not ok:
        raise ValueError(description)


def ranges(data):
    cells = nums(data)
    require(cells and len(cells) % 3 == 0, "expected two address cells and one size cell")
    for i in range(0, len(cells), 3):
        high, low, size = cells[i:i+3]
        start = (high << 32) | low
        require(size > 0 and start + size <= (1 << 64), "invalid memory reservation")
        yield start, start + size


def reserved_map(data):
    """The FDT header reserve map is separate from /reserved-memory child nodes."""
    size, struct_start, _, offset = unpack_from(">4I", data, 4)
    require(40 <= offset < struct_start <= size <= len(data) and offset % 8 == 0, "bad reserve map offset")
    while offset + 16 <= struct_start:
        start, length = unpack_from(">QQ", data, offset)
        if not start and not length:
            return
        require(length and start + length <= (1 << 64), "bad reserve map entry")
        yield start, start + length
        offset += 16
    raise ValueError("unterminated reserve map")


def overlaps(a, b):
    """Half-open physical address intervals."""
    return a[0] < b[1] and b[0] < a[1]


def check_memory(nodes, reservations=(), *, candidate=False):
    root = nodes["/reserved-memory"]
    require(nums(root["#address-cells"]) == (2,) and nums(root["#size-cells"]) == (1,),
            "unexpected reserved-memory cell counts")
    require(root.get("ranges") == b"", "expected direct physical addresses")
    fixed = [("FDT reserve map", interval) for interval in reservations]
    possible = []
    for name, node in nodes.items():
        if not name.startswith("/reserved-memory/") or name.count("/") != 2:
            continue
        if "reg" in node:
            fixed.extend((name, item) for item in ranges(node["reg"]))
        elif "size" in node:
            if candidate and name == POOL:
                continue
            if "alloc-ranges" not in node or any(overlaps(r, WINDOW) or overlaps(r, FRAME)
                                                  for r in ranges(node["alloc-ranges"])):
                possible.append(name)
        else:
            raise ValueError(f"no range or size on {name}")
    for name, interval in fixed:
        if candidate and name == SPLASH and interval == FRAME:
            continue
        require(not overlaps(interval, WINDOW), f"{name} overlaps the display allocation window")
        require(not overlaps(interval, FRAME), f"{name} overlaps the splash")
    return len(fixed), len(possible)


def check_display(nodes):
    pool = nodes[POOL]
    require(string(pool["compatible"]) == "shared-dma-pool" and "reusable" in pool and "no-map" not in pool,
            "unexpected pool type")
    require(nums(pool["size"]) == (64 * MIB,) and nums(pool["alignment"]) == (0, 2 * MIB),
            "unexpected pool size or alignment")
    require(list(ranges(pool["alloc-ranges"])) == [WINDOW] and "reg" not in pool, "unexpected pool window")
    require(list(ranges(nodes[SPLASH]["reg"])) == [FRAME] and "no-map" in nodes[SPLASH], "splash changed")
    fb = nodes["/chosen/framebuffer"]
    require(string(fb["compatible"]) == "simple-framebuffer", "missing simple-framebuffer")
    for key, value in (("width", 1080), ("height", 2400), ("stride", 4320)):
        require(nums(fb[key]) == (value,), f"bad framebuffer {key}")
    resolve = refs(nodes)
    for path in (DSI, DSI + "/panel@0", DECON, POOL, SPLASH, "/chosen/framebuffer"):
        require(string(nodes[path].get("status", b"okay")) in ("okay", "ok"), f"{path} disabled")
    require(string(nodes[DSI + "/panel@0"]["compatible"]) == "google,ak3b", "wrong panel")
    require([resolve[p] for p in nums(fb["memory-region"])] == [SPLASH], "wrong boot framebuffer")
    require(nodes[DECON]["memory-region-names"] == b"pool\0boot-framebuffer\0", "wrong DECON labels")
    require([resolve[p] for p in nums(nodes[DECON]["memory-region"])] == [POOL, SPLASH],
            "wrong DECON memory regions")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("candidate", type=Path)
    cli.add_argument("stock", type=Path, nargs="+", help="Local stock trees after applying overlay 18")
    args = cli.parse_args()
    try:
        for i, path in enumerate([args.candidate] + args.stock):
            nodes = tree(path)
            if i == 0:
                check_display(nodes)
            else:
                panel = nodes["/drmdsim@19440000/panel@1"]
                require(string(panel["compatible"]) == "google,ak3b" and string(panel["label"]) == "google-ak3b",
                        "missing stock AK3B panel description")
            count, possible = check_memory(nodes, reserved_map(path.read_bytes()), candidate=i == 0)
            print(f"{path.name} — {count} fixed ranges checked, {possible} possible dynamic overlaps")
    except (KeyError, ValueError, OSError) as exc:
        cli.error(str(exc))
    print("No static conflict found. Dynamic placement, bootloader changes and actual display handoff remain unverified.")


if __name__ == "__main__":
    main()
