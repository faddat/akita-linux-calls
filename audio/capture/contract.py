# SPDX-License-Identifier: GPL-2.0-only
"""Compile the disabled Akita EP1 candidate separately from the full-card study."""

import argparse
from pathlib import Path
import re
from subprocess import PIPE, STDOUT, run
from tempfile import TemporaryDirectory

from fetch import DTS, ROOT
from tree import nums, refs, tree

HERE = Path(__file__).resolve().parent
AUDIO = HERE.parent
CARD = "/sound-aoc-capture"
MODEL = "google,akita-aoc-capture-snd-card"
AOC = "/soc@0/aoc@154b0000"
PMIC = "/firmware/power-management/pmic-2"
GSA = "/soc@0/gsa@16490000"
MMU = "/soc@0/sysmmu@19090000"
SPI_PARENT = "/soc@0/usi@111c00c0"
MBOXES = [f"/soc@0/mailbox@{addr}" for addr in ("15200000", "15220000", "15240000")]
OFF = [
    AOC,
    CARD,
    PMIC,
    GSA,
    MMU,
    "/trusty",
    SPI_PARENT,
    SPI_PARENT + "/spi@111c0000",
    *MBOXES,
]
LINKS = {
    CARD + "/fe-ep1-tx-dai-link": ("EP1 capture", 0x40000000),
    CARD + "/be-internal-mic-tx-dai-link": ("INTERNAL_MIC_TX Capture", 0xC000000A),
}
ROUTE = "EP1 TX Mixer INTERNAL_MIC_TX"
CONTROLS = [
    ("BUILDIN MIC ID CAPTURE LIST", "0,1,-1,-1"),
    ("MIC DC Blocker", "1"),
    ("MIC Record Soft Gain (dB)", "22"),
    (ROUTE, "1"),
]


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def compile_candidate(kernel=ROOT, schema=None):
    # Do not modify build.py's full-card study or combine the two cards.
    source = b'#include "zuma-akita.dts"\n#include "akita-capture-only.dtsi"\n'
    preprocessed = run(
        [
            "clang",
            "-E",
            "-nostdinc",
            "-I",
            kernel / "include",
            "-I",
            kernel / DTS,
            "-I",
            AUDIO,
            "-x",
            "assembler-with-cpp",
            "-D__DTS__",
            "-",
        ],
        input=source,
        stdout=PIPE,
        check=True,
    ).stdout
    with TemporaryDirectory() as scratch:
        target = Path(scratch) / "capture.dtb"
        run(
            ["dtc", "-I", "dts", "-O", "dtb", "-o", target, "-"],
            input=preprocessed,
            check=True,
        )
        if schema is not None:
            # dt-validate can return zero after printing schema failures.
            result = run(
                ["dt-validate", "-s", schema, "-l", "gs201-aoc-sound", target],
                stdout=PIPE,
                stderr=STDOUT,
                text=True,
                check=True,
            )
            require(not result.stdout.strip(), result.stdout)
        return tree(target)


def check_tree(nodes):
    for path in OFF:
        require(
            nodes.get(path, {}).get("status") == b"disabled\0",
            f"{path} must be disabled",
        )
    card = nodes[CARD]
    require(
        card["compatible"] == b"google,akita-aoc-sound\0google,zuma-aoc-sound\0",
        "card compatible",
    )
    require(card["model"] == MODEL.encode() + b"\0", "UCM long name")
    handles = refs(nodes)
    aoc = nodes[AOC]
    require(aoc["compatible"] == b"google,zuma-aoc\0", "AoC parent")
    require(nums(aoc["#sound-dai-cells"]) == (1,), "DAI cells")
    for name, value in [("board-id", 0x40402), ("board-rev", 0x10000)]:
        require(nums(aoc["google," + name]) == (value,), name)
    for prop, path in {
        "google,gsa": GSA,
        "google,sysmmu": MMU,
        "memory-region": "/reserved-memory/aoc@94000000",
        "sensor-1v8-supply": PMIC + "/regulators/ldo7s",
        "sensor-3v3-supply": PMIC + "/regulators/ldo5s",
    }.items():
        require([handles.get(h) for h in nums(aoc[prop])] == [path], prop)
    cells = nums(aoc["mboxes"])
    expected = [(path, ch) for path in MBOXES for ch in range(16)]
    require(
        len(cells) == 96
        and [(handles.get(h), c) for h, c in zip(cells[::2], cells[1::2])] == expected,
        "AoC mailbox channels",
    )
    children = {p for p in nodes if p.startswith(CARD + "/")}
    require(
        children == set(LINKS) | {p + "/cpu" for p in LINKS}, "unexpected link or codec"
    )
    require(
        {p for p, n in nodes.items() if "link-name" in n} == set(LINKS),
        "extra DAI link",
    )
    require(
        not any(
            "amplifier@" in p or b"cs35l41" in n.get("compatible", b"")
            for p, n in nodes.items()
        ),
        "amplifier present",
    )
    for path, (name, port) in LINKS.items():
        require(nodes[path] == {"link-name": name.encode() + b"\0"}, name)
        cpu = nodes[path + "/cpu"]
        require(set(cpu) == {"sound-dai"}, name + " CPU")
        cells = nums(cpu["sound-dai"])
        require(
            len(cells) == 2 and handles.get(cells[0]) == AOC and cells[1] == port,
            name + " port",
        )


def check_ucm(profile):
    data = "\n".join(line.split("#", 1)[0] for line in profile.splitlines())
    require(re.findall(r'SectionDevice\."([^"]+)"', data) == ["Mic"], "Mic device")
    require("Playback" not in data, "playback section")
    for section, settings in [("Enable", CONTROLS), ("Disable", [(ROUTE, "0")])]:
        sequences = re.findall(section + r"Sequence\s*\[([^\]]*)\]", data)
        expected = [f"cset \"name='{name}' {value}\"" for name, value in settings]
        require(
            len(sequences) == 1
            and [s.strip() for s in sequences[0].splitlines() if s.strip()] == expected,
            section + " controls",
        )
    require(len(re.findall(r"\bcset\b", data)) == len(CONTROLS) + 1, "extra controls")
    for key, value in {
        "CaptureChannels": "2",
        "CaptureRate": "48000",
        "CapturePCM": (
            '"hw:${CardId},${find-device:type=pcm,stream=capture,'
            "field=id,regex='^EP1 capture'}\""
        ),
    }.items():
        require(re.findall(rf"^\s*{key}\s+(.+?)\s*$", data, re.M) == [value], key)


def check_sources(kernel=ROOT):
    alsa = kernel / "drivers/soc/google/aoc/alsa"
    card = (alsa / "aoc_alsa_card.c").read_text()
    path = (alsa / "aoc_alsa_path.c").read_text()
    drv = (alsa / "aoc_alsa_drv.c").read_text()
    for marker in (
        '.compatible = "google,zuma-aoc-sound"',
        '{ AOC_PORT_EP1_CAPTURE, "audio_capture0", AOC_FE_PCM }',
        "MK_BE_RES_ITEM(INTERNAL_MIC_TX, &aoc_i2s_ops, hw_params_fixup)",
        "MK_BE_PARAMS(INTERNAL_MIC_TX, SNDRV_PCM_FORMAT_S16_LE, 2, 48000)",
        "alloc_aoc_audio_service(CMD_OUTPUT_CHANNEL",
    ):
        require(marker in card, marker)
    for marker in (
        '{ "EP1_TX", NULL, "EP1 TX Mixer" }',
        '{ "EP1 TX Mixer", "INTERNAL_MIC_TX", "INTERNAL_MIC_TX" }',
        '{ "INTERNAL_MIC_TX", NULL, "INTERNAL_MIC_TX Capture" }',
    ):
        require(marker in path, marker)
    for marker in ('"audio_capture0"', "if (nservices == ARRAY_SIZE(service_lists))"):
        require(marker in drv, marker)
    # The small fetch.py cache omits the mixer's source. The complete
    # kernel smoke test additionally pins it and checks these three names.
    ctl = alsa / "aoc_alsa_ctl.c"
    if ctl.is_file():
        text = ctl.read_text()
        for name, _ in CONTROLS[:-1]:
            require(f'"{name}"' in text, name)
    ucm = AUDIO / "ucm2"
    master = ucm / "conf.d/aoc-snd-card" / (MODEL + ".conf")
    require(
        'File "/Google/akita-capture-only/HiFi.conf"' in master.read_text(),
        "UCM lookup",
    )
    check_ucm((ucm / "Google/akita-capture-only/HiFi.conf").read_text())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", type=Path, default=ROOT)
    parser.add_argument(
        "--schema", type=Path, help="also run dt-validate on this schema tree"
    )
    args = parser.parse_args()
    check_tree(compile_candidate(args.kernel, args.schema))
    check_sources(args.kernel)
    print(
        "Disabled candidate checked: EP1 capture, INTERNAL_MIC_TX, 48 mailbox channels and UCM."
    )
    print(
        "Unpatched #313 assigns PCM 0. Run check-module.sh separately for the PCM 8 fix."
    )
