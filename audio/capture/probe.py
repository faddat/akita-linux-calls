# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the pinned card sorter and PCM number check with no kernel or ALSA I/O."""

from pathlib import Path
from subprocess import run
import sys


def span(text, start, stop):
    left = text.index(start)
    return text[left : text.index(stop, left)]


def probe(kernel, patched_card):
    # check-module.sh verifies the hashes before running this private build.
    alsa = kernel / "drivers/soc/google/aoc/alsa"
    card = patched_card.read_text()
    pcm = (alsa / "aoc_alsa_pcm.c").read_text()
    header = (alsa / "aoc_alsa.h").read_text()
    scratch = patched_card.parent
    # Include upstream functions verbatim, including the patch's topology
    # condition and the actual -EINVAL branch. Stub only kernel plumbing.
    snippets = [
        span(header, "enum uc_device_id", "#define AOC_AUDIO_CAPUTRE_DEVICE_MASK"),
        span(card, "enum aoc_fe_kind", "static const char *const aoc_fe_platform"),
        span(card, "struct aoc_fe_desc {", "static int aoc_of_parse_link_cpu("),
        span(card, "static unsigned int aoc_link_rank(", "/* The card's links"),
        "static void apply_fix(struct snd_soc_card *card, const char *node) {",
        span(card, "if (card->num_links == 2 &&", "return 0;"),
        "}",
        "static int check_open(struct snd_soc_pcm_runtime *rtd, int idx) {",
        span(
            pcm,
            "if (!(rtd->dai_link->id & (AOC_BE | AOC_NOHOST))",
            'pr_debug("chip open',
        ),
        "return 0; }",
        span(
            (alsa / "aoc_alsa_drv.c").read_text(),
            "static const char *const audio_service_names[]",
            "static struct aoc_service_resource",
        ),
    ]
    (scratch / "driver.inc").write_text("\n".join(snippets))
    binary = scratch / "check-pcm"
    run(
        [
            "clang",
            "-std=gnu2x",
            "-Wall",
            "-Werror",
            "-iquote",
            kernel / "include",
            "-I",
            alsa,
            "-I",
            scratch,
            Path(__file__).with_name("probe.c"),
            "-o",
            binary,
        ],
        check=True,
    )
    run([binary], check=True)


if __name__ == "__main__":
    probe(Path(sys.argv[1]), Path(sys.argv[2]))
