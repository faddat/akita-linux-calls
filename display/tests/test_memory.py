# SPDX-License-Identifier: GPL-2.0-only
"""Check boundaries, conflicts and malformed inputs with synthetic DT properties."""
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_memory import FRAME, WINDOW, check_memory, ranges, reserved_map


def cells(*values):
    return struct.pack(">" + "I" * len(values), *values)


def memory():
    return {"/reserved-memory": {"#address-cells": cells(2), "#size-cells": cells(1), "ranges": b""}}


class DisplayTest(unittest.TestCase):
    def test_high_banks(self):
        self.assertEqual(list(ranges(cells(0, 20, 5, 8, 20, 5))), [(20, 25), (8 << 32 | 20, 8 << 32 | 25)])

    def test_adjacent_and_overlap(self):
        nodes = memory()
        for begin, end in (WINDOW, FRAME):
            for offset in (begin - 2, end):
                nodes["/reserved-memory/neighbor"] = {"reg": cells(0, offset, 2)}
                self.assertEqual(check_memory(nodes), (1, 0))
            for offset in (begin - 1, begin, end - 1):
                nodes["/reserved-memory/neighbor"] = {"reg": cells(0, offset, 2)}
                with self.assertRaisesRegex(ValueError, "overlaps"):
                    check_memory(nodes)

    def test_reservations(self):
        header = cells(0xd00dfeed, 84, 72, 80, 40) + bytes(20)
        data = header + struct.pack(">QQ", WINDOW[0], 0x20) + bytes(28)
        with self.assertRaisesRegex(ValueError, "FDT reserve map"):
            check_memory(memory(), reserved_map(data))
        with self.assertRaisesRegex(ValueError, "unterminated"):
            list(reserved_map(header + bytes([1]) * 44))

    def test_movable(self):
        nodes = memory()
        nodes["/reserved-memory/other"] = {"size": cells(8192)}
        self.assertEqual(check_memory(nodes), (0, 1))
        nodes["/reserved-memory/other"]["alloc-ranges"] = cells(9, 0, 0x80000000)
        self.assertEqual(check_memory(nodes), (0, 0))
        nodes["/reserved-memory/other"]["alloc-ranges"] += cells(0, 0x80000000, 0x80000000)
        self.assertEqual(check_memory(nodes), (0, 1))

    def test_unexpected_layout(self):
        for data in [b"", cells(0), cells(0, 1), cells(0, 0, 0)]:
            with self.assertRaises(ValueError):
                list(ranges(data))
        nodes = memory()
        nodes["/reserved-memory"]["#size-cells"] = cells(2)
        with self.assertRaises(ValueError):
            check_memory(nodes)
