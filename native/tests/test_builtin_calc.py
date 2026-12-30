# SPDX-License-Identifier: GPL-2.0-only
"""Offline key sequences using the RAM image's pure-Python decimal path."""

from pathlib import Path
import runpy
import sys
import unittest
from unittest.mock import patch


SOURCE = Path(__file__).resolve().parents[1] / "compact/apps/calc.py"
with patch.dict(sys.modules, {"gi": None, "_decimal": None}):
    sys.modules.pop("decimal", None)
    calc = runpy.run_path(str(SOURCE))
    decimal = sys.modules["_pydecimal"]

Calculator = calc["Calculator"]
press = calc["press"]


def enter(keys, start=None):
    state = start if start is not None else Calculator()
    for key in keys:
        state = press(state, key)
    return state


class TouchCalculator(unittest.TestCase):
    def test_exact_decimal_and_guard_digits(self):
        self.assertIs(calc["Decimal"], decimal.Decimal)
        with decimal.localcontext() as context:
            context.prec = 3
            context.rounding = decimal.ROUND_DOWN
            context.clear_flags()
            for keys, expected in (("0.1+0.2=", "0.3"), ("2÷3=", "0.66666666667"),
                                   ("1÷3×3−1=", "0"), ("1÷7×7=", "1"),
                                   ("123456×123456=", "15241383936")):
                with self.subTest(keys=keys):
                    self.assertEqual(enter(keys).display, expected)
            self.assertFalse(any(context.flags.values()))
            self.assertEqual(context.prec, 3)

    def test_entry_sign_decimal_and_backspace(self):
        for keys, expected in (("000.1.20", "0.120"), ("±.5", "-0.5"), ("12±±", "12"),
                               ("±2⌫", "0"), ("1.20⌫⌫", "1."), ("7+±2=", "5"),
                               ("4×±.5=", "-2"), ("±0=", "0"), ("1+2=±", "-3")):
            with self.subTest(keys=keys):
                self.assertEqual(enter(keys).display, expected)
        pending = enter("18×")
        self.assertEqual(pending.caption, "18 ×")
        self.assertEqual(press(pending, "⌫").caption, "")
        self.assertEqual(press(pending, "⌫").display, "18")

    def test_chaining_operator_change_and_repeated_equals(self):
        self.assertEqual(enter("2+3×4=").display, "20")
        self.assertEqual(enter("6+×7=").display, "42")
        self.assertEqual(enter("7+=").display, "14")
        result = enter("9−2===")
        self.assertEqual((result.display, result.caption), ("3", "5 − 2 ="))
        self.assertEqual(enter(".25=", result).display, "0.25")
        self.assertEqual(enter("×4=", result).display, "12")
        self.assertEqual(press(result, "AC"), Calculator())
        self.assertEqual(press(enter("7+12"), "AC"), Calculator())

    def test_percentage_uses_the_left_operand_only_for_add_and_subtract(self):
        for keys, expected in (("50%", "0.5"), ("200+10%=", "220"), ("90−20%=", "72"),
                               ("150×12%=", "18"), ("500÷25%=", "2000"), ("8+10%2=", "10")):
            with self.subTest(keys=keys):
                self.assertEqual(enter(keys).display, expected)

    def test_bounds_and_error_recovery(self):
        self.assertEqual(enter("9" * 50).display, "9" * 12)
        self.assertEqual(enter("±0.1234567890123").display, "-0.12345678901")
        self.assertEqual(enter("0.00000000001=").display, "0.00000000001")
        for keys in ("0÷0=", "5÷0+", "8÷±0=", "999999999999+1=", "0.00000000001÷10="):
            with self.subTest(keys=keys):
                failed = enter(keys)
                self.assertEqual(failed.display, "Error")
                self.assertEqual(failed.caption, "Cannot divide by zero" if "÷0" in keys or "±" in keys
                                 else "Result out of range")
                self.assertEqual(press(failed, "="), failed)
                self.assertEqual(press(failed, "AC"), Calculator())
                self.assertEqual(press(failed, "⌫"), Calculator())
                self.assertEqual(enter("1+2=", failed).display, "3")

    def test_keypad_is_bounded_and_accepts_only_its_keys(self):
        rows = calc["KEYS"]
        self.assertEqual([len(row) for row in rows], [4] * 5)
        keys = {key for row in rows for key in row}
        self.assertEqual(keys, set("0123456789.±⌫%+−×÷=") | {"AC"})
        for state in (Calculator(), enter("±1.2"), enter("4÷"), enter("4×5%"), enter("3+5="), enter("7÷0=")):
            for key in keys:
                result = press(state, key)
                self.assertLessEqual(len(result.display), 14)
                self.assertLessEqual(len(result.caption), 33)
        for key in ("", "2+2", "e", "()", None):
            with self.assertRaises(ValueError):
                press(Calculator(), key)
