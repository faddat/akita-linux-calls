# SPDX-License-Identifier: GPL-2.0-only
"""Compile a disabled akita board candidate for offline inspection only."""

from subprocess import run
from textwrap import dedent, indent
from fetch import AUDIO, MODEM, HERE, BOARD, ROOT

OUT = HERE / "out"


def section(name, first, last):
    # These spans are for the two pinned GPL trees in fetch.py.
    lines = (BOARD / name).read_text().splitlines()
    return "\n".join(lines[first - 1 : last]) + "\n"


def modem():
    host = section("modem-zuma.dtsi", 1180, 1222)
    io = section("modem-zuma-pinctrl.dtsi", 525, 540)
    board = section("modem-zuma-husky.dts", 274, 304)
    for label, path in [
        ("cp_rmem", "cp-rmem@ea400000"),
        ("cp_msi_rmem", "cp-msi@f6200000"),
        ("cp_rmem_1", "cp-rmem1@e8000000"),
    ]:
        board = board.replace("<&" + label + ">", "<&{/reserved-memory/" + path + "}>")
    # The existing zuma reservations are reused. Do not claim a fourth region
    # for the AoC voice buffer without a driver that can own it.
    return (
        "&soc {\n" + indent(dedent(host), "\t") + "};\n\n"
        "&pinctrl_hsi1 {\n"
        + io
        + "};\n\n"
        + section("modem-zuma-husky.dts", 675, 750)
        + "\n"
        + board
        + "\n"
        "/* CPIF and the separate link owner both remain disabled. */\n"
        + section("modem-zuma-husky.dts", 317, 641)
    )


def sound():
    def husky(start, end):
        return section("zuma-husky.dts", start, end)

    s = (
        """#include <dt-bindings/sound/google,aoc.h>

/* The AoC ID differs from the boot overlay ID 0x40406. */
&aoc {
	google,board-id = <0x40402>;
	google,board-rev = <0x10000>;
	sensor-1v8-supply = <&sensor_1v8>;
	sensor-3v3-supply = <&sensor_3v3>;
	status = "disabled";
};

&acpm_ipc {
	pmic-2 {
		compatible = "samsung,s2mpg15-pmic";
		status = "disabled";

		regulators {
"""
        + husky(261, 273)
        + "\t\t};\n\t};\n};\n"
    )
    for controller, start, end in [
        ("far_alive", 434, 438),
        ("gpio_alive", 442, 446),
        ("custom_alive", 451, 456),
        ("peric0", 496, 501),
        ("hsi1", 735, 740),
    ]:
        s += "\n&pinctrl_" + controller + " {\n" + husky(start, end) + "};\n"
    # Leave electrical limits and rail providers unresolved. This is only
    # the bus topology. Do not reuse another phone's protection profile.
    amps = husky(930, 997)
    amps = (
        "\n".join(
            row
            for row in amps.splitlines()
            if not any(
                k in row for k in ("\tcirrus,", "-supply", "/*", "sound-name-prefix")
            )
        )
        + "\n"
    )
    amps = amps.replace("&spi19 {", '&spi19 {\n\tstatus = "disabled";')
    amps = amps.replace(
        "amplifier@0 {", 'amplifier@0 {\n\t\tsound-name-prefix = "Top";'
    )
    amps = amps.replace(
        "amplifier@1 {", 'amplifier@1 {\n\t\tsound-name-prefix = "Bottom";'
    )
    # Use the ASoC port macros from the same branch as the AoC. Independently
    # verify each (stream, DAI) pair against all four stock images in check.py.
    card = section("zumapro-tegu.dts", 200, 655)
    card = card.replace(
        '"google,zumapro-aoc-sound";',
        '"google,akita-aoc-sound", "google,zuma-aoc-sound";\n\t\tstatus = "disabled";',
    )
    card = card.replace("tegu-aoc-snd-card", "akita-aoc-snd-card")
    card = card.replace(
        "<&tas2572_top>, <&tas2572_bottom>", "<&amp_top 0>, <&amp_bottom 0>"
    )
    return s + "\n" + amps + "\n/ {\n" + card + "};\n"


def compile_dts(source, target):
    result = run(
        [
            "clang",
            "-E",
            "-nostdinc",
            "-I",
            ROOT / "include",
            "-I",
            BOARD,
            "-x",
            "assembler-with-cpp",
            "-D__DTS__",
            source,
        ],
        check=True,
        capture_output=True,
    )
    run(
        ["dtc", "-I", "dts", "-O", "dtb", "-o", target, "-"],
        input=result.stdout,
        check=True,
    )


def build():
    OUT.mkdir(exist_ok=True)
    for name, code in (("modem", modem()), ("sound", sound())):
        (OUT / f"akita-{name}.dtsi").write_text(
            "// SPDX-License-Identifier: GPL-2.0-only\n"
            "/* Copyright 2020-2023 Google LLC (Zuma pin banks and groups)\n"
            " * Akita offline study. No hardware enablement.\n"
            f" * Derived from Somnius/linux-omarchy-mobile {AUDIO}\n"
            f" * and {MODEM}. See README.md.\n */\n\n" + code
        )
    wrapper = OUT / "study.dts"
    wrapper.write_text(
        '#include "zuma-akita.dts"\n#include "akita-modem.dtsi"\n'
        '#include "akita-sound.dtsi"\n'
    )
    compile_dts(BOARD / "zuma-akita.dts", OUT / "baseline.dtb")
    compile_dts(wrapper, OUT / "study.dtb")


if __name__ == "__main__":
    build()
