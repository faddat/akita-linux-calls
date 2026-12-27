"""Fetch only Linux device tree references and headers. All revisions pinned."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import re
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
ROOT = HERE / "upstream"
AUDIO = "ed41cf3c896aed3b8a1cc0d202b944318d56d02f"
MODEM = "058a439b372f93b3118b078fb8fb6d83588b8ae5"
DTS = "arch/arm64/boot/dts/exynos/google/"
BOARD = ROOT / DTS


def fetch(name, rev=AUDIO):
    p = (
        BOARD / ("modem-" + Path(name).name)
        if rev == MODEM and name.startswith(DTS)
        else ROOT / name
    )
    if not p.exists():
        url = f"https://raw.githubusercontent.com/Somnius/linux-omarchy-mobile/{rev}/{name}"
        data = urlopen(url, timeout=30).read()
        if name == "include/dt-bindings/input/linux-event-codes.h":
            # raw.githubusercontent.com returns the symlink text.
            data = b"#include <uapi/linux/input-event-codes.h>\n"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return p.read_text()


def main():
    pending = {
        DTS + i for i in ("zuma-husky.dts", "zuma-akita.dts", "zumapro-tegu.dts")
    }
    pending.update(
        [
            "Documentation/devicetree/bindings/sound/google,gs201-aoc-sound.yaml",
            "include/uapi/linux/input-event-codes.h",
        ]
    )
    done = set()
    with ThreadPoolExecutor(5) as pool:
        while pending:
            batch = sorted(pending - done)
            done.update(batch)
            pending.clear()
            for name, body in zip(batch, pool.map(fetch, batch)):
                for inc in re.findall(r'^\s*#include\s+["<]([^>"]+)', body, re.M):
                    pending.add(
                        "include/" + inc
                        if inc.startswith(("dt-bindings/", "uapi/"))
                        else str(Path(name).parent / inc)
                    )
    fetch("Documentation/devicetree/bindings/sound/sound-card-common.yaml")
    fetch("Documentation/devicetree/bindings/sound/sound-dai.yaml")
    for filename in (
        "shm_ipc.c",
        "modem_main.c",
        "modem_ctrl_s5100.c",
        "pcie-gs201-compat.c",
        "Kconfig",
    ):
        fetch("drivers/soc/google/cpif/" + filename, MODEM)
    for suffix in ("card", "drv", "incall", "voice", "path", "stubs"):
        fetch("drivers/soc/google/aoc/alsa/aoc_alsa_" + suffix + ".c")
    for name in ("zuma-husky.dts", "zuma.dtsi", "zuma-pinctrl.dtsi"):
        fetch(DTS + name, MODEM)


if __name__ == "__main__":
    main()
