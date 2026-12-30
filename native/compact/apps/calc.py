# SPDX-License-Identifier: GPL-2.0-only
"""A four-function pocket calculator. Operations chain from left to right."""

from decimal import Context, Decimal, DecimalException, ROUND_HALF_EVEN, localcontext
from typing import NamedTuple


DIGITS = 12
OPERATORS = ("+", "−", "×", "÷")
KEYS = (
    ("AC", "⌫", "%", "÷"),
    ("7", "8", "9", "×"),
    ("4", "5", "6", "−"),
    ("1", "2", "3", "+"),
    ("±", "0", ".", "="),
)
# An exact product of two inputs fits, with room for guard digits.
WORK = Context(prec=DIGITS * 2 + 4, rounding=ROUND_HALF_EVEN)


def number(value):
    """Fit a result to the display without losing a sign or showing false zero."""
    if not value:
        return "0"
    exponent = value.adjusted()
    if exponent < 1 - DIGITS or exponent >= DIGITS:
        raise OverflowError
    places = DIGITS - max(1, exponent + 1)
    with localcontext(WORK):
        text = format(value, f".{places}f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if len(text.lstrip("-").replace(".", "")) > DIGITS:
        raise OverflowError
    return text


class Calculator(NamedTuple):
    total: Decimal = Decimal(0)
    op: str = ""
    # Preserve an unfinished decimal verbatim. A percentage is a computed
    # operand and can retain more precision than fits in the readout.
    entry: str | Decimal | None = None
    repeat: tuple[str, Decimal] | None = None
    history: str = ""
    error: str = ""

    @property
    def current(self):
        return self.total if self.entry is None else Decimal(self.entry)

    @property
    def display(self):
        if self.error:
            return "Error"
        return self.entry if isinstance(self.entry, str) else number(self.current)

    @property
    def caption(self):
        if self.op:
            return f"{number(self.total)} {self.op}"
        return self.error or self.history


def _binary(left, op, right):
    if op == "+":
        return left + right
    if op == "−":
        return left - right
    if op == "×":
        return left * right
    if op == "÷":
        if not right:
            raise ZeroDivisionError
        # Keep extra digits in repeating quotients until the next operation
        # rounds them, so 1 ÷ 3 × 3 − 1 gives 0 rather than a tiny residue.
        with localcontext(WORK) as division:
            division.prec += 4
            return left / right
    raise ValueError("Unknown operation")


def _step(state, key):
    entry = state.entry
    left, op = state.total, state.op
    if key == "." or key in "0123456789":
        text = entry if isinstance(entry, str) else ""
        if key == ".":
            if "." in text:
                return state
            text = (text or "0") + "."
        else:
            if text in ("0", "-0"):
                text = text[:-1]
            if sum(c.isdigit() for c in text) >= DIGITS:
                return state
            text += key
        return Calculator(left, op, text)
    if key == "⌫":
        if op and entry is None:
            return Calculator(left)
        text = state.display[:-1]
        return Calculator(left, op, "0" if text in ("", "-") else text)
    if key == "±":
        if isinstance(entry, str):
            return Calculator(left, op, entry[1:] if entry.startswith("-") else "-" + entry)
        if entry is not None:
            return Calculator(left, op, -entry)
        if op or not left:
            return Calculator(left, op, "-0")
        return Calculator(-left)

    value = state.current
    if key == "%":
        if op and entry is None:
            return state
        # Add/subtract a percentage of the left operand. For multiply,
        # divide and standalone use, convert the number to a fraction.
        part = (left * value if op in ("+", "−") else value) / 100
        if op:
            return Calculator(left, op, part)
        return Calculator(part, history=f"{number(value)} %")
    if key in OPERATORS:
        if op and entry is None:
            return Calculator(left, key)
        total = _binary(left, op, value) if op else value
        return Calculator(total, key)
    if key == "=":
        if not op:
            if not state.repeat:
                return Calculator(value)
            op, value = state.repeat
        result = _binary(left, op, value)
        history = f"{number(left)} {op} {number(value)} ="
        return Calculator(result, repeat=(op, value), history=history)
    raise ValueError("Unknown calculator key")


def press(state, key):
    """Apply one key without touching GTK or the caller's decimal context."""
    if key == "AC" or (state.error and key == "⌫"):
        return Calculator()
    if not isinstance(key, str) or len(key) != 1:
        raise ValueError("Unknown calculator key")
    if state.error:
        if key not in "0123456789.±":
            return state
        state = Calculator()
    with localcontext(WORK):
        try:
            result = _step(state, key)
            if not isinstance(result.entry, str):
                number(result.current)  # Check the range before retaining an operand.
            return result
        except ZeroDivisionError:
            return Calculator(error="Cannot divide by zero")
        except (OverflowError, DecimalException):
            return Calculator(error="Result out of range")


# Install this provider only on the calculator's own controls. The keypad
# shares the launcher's primary button color for Equals.
_CSS = b"""
.calc-screen { padding: 11px 14px; border-radius: 18px; }
.calc-history { font-size: 13px; }
.calc-display { font-family: "Source Code Pro", monospace; font-size: 39px; }
.calc-display.medium { font-size: 30px; }
.calc-display.compact { font-size: 24px; }
button.calc-key { min-width: 0; min-height: 46px; padding: 1px; border-radius: 16px; }
label.calc-key { font-size: 22px; }
label.calc-function { color: #bcd5e7; font-size: 19px; }
label.calc-clear { color: #ffaaa7; font-size: 18px; }
label.calc-operator { font-size: 26px; }
button.calc-operator { background-image: none; background-color: #183e39; color: #80f0bc; }
button.calc-operator.pending { box-shadow: inset 0 0 0 2px #80f0bc; }
button.calc-operator:active { background-color: #256555; }
"""

_NAMES = {"AC": "All clear", "⌫": "Backspace", "%": "Percent", "±": "Change sign",
          ".": "Decimal point", "+": "Add", "−": "Subtract", "×": "Multiply", "÷": "Divide", "=": "Equals"}


def build(ui):
    from gi.repository import Gtk, Pango

    css = Gtk.CssProvider()
    css.load_from_data(_CSS)

    def styled(widget, name):
        widget.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        return ui.style(widget, name)

    root = ui.box(gap=10)
    screen = styled(ui.style(ui.box(gap=3), "card"), "calc-screen")
    caption = styled(ui.label("", "subtle", wrap=False), "calc-history")
    display = styled(ui.label("", "numeric", wrap=False), "calc-display")
    caption.set_ellipsize(Pango.EllipsizeMode.START)
    display.set_size_request(-1, 52)
    for label in (caption, display):
        label.set_xalign(1.0)
        screen.pack_start(label, False, True, 0)
    root.pack_start(screen, False, True, 0)

    grid = Gtk.Grid(row_spacing=8, column_spacing=8, row_homogeneous=True, column_homogeneous=True)
    root.pack_start(grid, True, True, 0)
    operators = {}
    state = Calculator()

    def refresh():
        text = state.display.replace("-", "−")
        context = display.get_style_context()
        context.remove_class("compact")
        context.remove_class("medium")
        if len(text) > 8:
            context.add_class("compact" if len(text) > 11 else "medium")
        display.set_text(text)
        caption.set_text(state.caption.replace("-", "−") or " ")
        for key, context in operators.items():
            if key == state.op:
                context.add_class("pending")
            else:
                context.remove_class("pending")

    def tap(key):
        nonlocal state
        state = press(state, key)
        refresh()

    for row, keys in enumerate(KEYS):
        for column, key in enumerate(keys):
            title = "" if key == "⌫" else key
            button = ui.button(title, lambda key=key: tap(key), "primary" if key == "=" else "")
            button.set_size_request(48, 52)
            style = "calc-key"
            if key in OPERATORS:
                style += " calc-operator"
                operators[key] = button.get_style_context()
            elif key == "AC":
                style += " calc-clear"
            elif key in ("±", "%"):
                style += " calc-function"
            styled(button, style)
            if key == "⌫":
                button.set_image(Gtk.Image.new_from_icon_name("edit-clear-symbolic", Gtk.IconSize.LARGE_TOOLBAR))
                button.set_always_show_image(True)
            else:
                styled(button.get_child(), style)
            if key in _NAMES:
                button.get_accessible().set_name(_NAMES[key])
            grid.attach(button, column, row, 1, 1)
    refresh()
    return root
