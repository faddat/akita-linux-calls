#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Recompile only four driver objects and two disabled study DTBs in isolated scratch."""

import argparse
import hashlib
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT))
from tree import tree  # noqa: E402
from cellular.contract import IPC, MODULES, OFF, OPTIONS, PACKET_CACHE, audit, compare_noncoherent  # noqa: E402

# SHA-256 of the normalized first Kbuild command line, with source prefixes
# replaced by $SRC/. Never run any shell text from a build record.
COMMANDS = {
    "drivers/pci/controller/dwc/pcie-gs201-cp.c": "783cb81c62d2693ca7b91f54cba70cb1eb32de36131e9846feddfe0ab12947ec",
    "drivers/phy/samsung/phy-zuma-pcie.c": "4a7d4877789d82cce22b3e9b8081406e798898ff6d2ec0a748711492b8bd3eb7",
    "drivers/soc/google/cpif/modem_main.c": "642ef4b6b18d4bc9a080061755d7da18372dcfd4c51b509aa1d2bf9e14fb3181",
    "drivers/soc/google/cpif/shm_ipc.c": "4f674b1c89d2f652347b90aff41e2a73ac48cf0c2fd544ddc84794d818cf2418",
}
OVERLAY = "ba2c02b5e6afaf87144ee7d92f539d701633559456c2ae334254350971ae0dec"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def flags(src, out, name):
    obj = Path(name).with_suffix(".o")
    record = out / obj.with_name("." + obj.name + ".cmd")
    line = record.read_text().splitlines()[0].replace(str(src) + "/", "$SRC/").strip()
    require(
        hashlib.sha256(line.encode()).hexdigest() == COMMANDS[name],
        "Kbuild command changed for " + name,
    )
    argv = shlex.split(line.partition(" := ")[2])
    require(
        argv[0] == "clang"
        and argv[1].startswith("-Wp,-MMD,")
        and argv[-4:] == ["-c", "-o", str(obj), "$SRC/" + name],
        "unrecognized command",
    )
    # Omit dependency generation and replace both input and output explicitly.
    return [arg.replace("$SRC/", str(src) + "/") for arg in argv[2:-4]]


def run(work, *argv):
    subprocess.run(argv, cwd=work, check=True)


def compile_unit(src, out, work, name, variant):
    target = work / (Path(name).stem + "-" + variant + ".o")
    opts = ["-DAKITA_CPIF_STUDY"] if variant == "study" else []
    run(
        work,
        "clang",
        "-I" + str(work / "include"),
        "-fmacro-prefix-map=" + str(work) + "/=",
        *flags(src, out, name),
        *opts,
        "-c",
        "-o",
        target,
        work / name,
    )
    data = target.read_bytes()
    require(
        data[:6] == b"\x7fELF\x02\x01" and data[16:20] == b"\x01\0\xb7\0",
        "expected AArch64 ELF relocatable",
    )
    return target


def build_tree(src, work, variant):
    dts = src / "arch/arm64/boot/dts/exynos/google"
    wrapper = work / "study.dts"
    wrapper.write_text('#include "zuma-akita.dts"\n#include "akita-modem.dtsi"\n')
    run(
        work,
        "clang",
        "-E",
        "-nostdinc",
        "-I",
        src / "include",
        "-I",
        dts,
        "-x",
        "assembler-with-cpp",
        "-D__DTS__",
        wrapper,
        "-o",
        "board.pp.dts",
    )
    dtb = work / (variant + ".dtb")
    run(work, "dtc", "-I", "dts", "-O", "dtb", "-o", dtb, "board.pp.dts")
    return dtb


def compare(before, after, config):
    require(
        all(after[path]["status"] == b"disabled\0" for path in OFF), "candidate is not disabled"
    )
    expected = {
        **before,
        "/cpif": {**before["/cpif"], **dict.fromkeys(PACKET_CACHE, bytes(4))},
        IPC: {**before[IPC], "region,cached": bytes(4)},
    }
    require(after == expected, "change outside the nine memory cells")
    result = audit(after, config)
    require(result == compare_noncoherent(before, config), "unexpected memory profile")
    require(
        len(result.findings) == 2 and (result.ports, result.rmnet) == (5, 30),
        "unexpected fallback or endpoint result",
    )


def mapper_fixture(src, work, pins):
    # Compile the pinned mapping helpers themselves with local recording stubs.
    # No device entry points, physical addresses or kernel mappings are involved.
    pieces = []
    for name, spans in (
        ("shm_ipc.c", ((126, 137), (382, 423))),
        ("link_rx_pktproc.h", ((338, 357),)),
    ):
        path = "drivers/soc/google/cpif/" + name
        data = (src / path).read_bytes()
        require(hashlib.sha256(data).hexdigest() == pins[path], "mapper source drift")
        lines = data.decode().splitlines(keepends=True)
        for first, last in spans:
            pieces.extend(lines[first - 1 : last])
    (work / "mapping.inc").write_text("".join(pieces))


def study(src, out, work):
    require(not re.search(r"[\s\x00]", str(src)), "source path cannot contain whitespace")
    pins = {
        p: sha
        for sha, p in (
            line.split()
            for line in (ROOT / "cellular/contract/sources.sha256").read_text().splitlines()
        )
    }
    for name, sha in pins.items():
        if name.startswith("drivers/"):
            require(digest(src / name) == sha, "unexpected driver source " + name)
    config = (out / ".config").read_text()
    symbols = set(
        re.findall(
            r"^#define CONFIG_(\w+) 1$", (out / "include/generated/autoconf.h").read_text(), re.M
        )
    )
    required = set(OPTIONS) | {key + "_MODULE" for key in MODULES}
    unsupported = {"LINK_DEVICE_PCIE_IOMMU", "EXYNOS_CPIF_IOMMU", "EXYNOS_CPIF_NETRX_MGR"}
    require(
        required <= symbols and not symbols & unsupported, "inconsistent generated kernel headers"
    )
    overlay = ROOT / "out/akita-modem.dtsi"
    require(digest(overlay) == OVERLAY, "unexpected study input")
    shutil.copyfile(overlay, work / overlay.name)
    for name in COMMANDS:
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / name, work / name)
    # Relative -I paths from the prepared build now resolve under scratch.
    for name in ("include", "arch/arm64/include"):
        shutil.copytree(out / name, work / name)
    (work / "include/linux/soc/google").mkdir(parents=True, exist_ok=True)
    original = build_tree(src, work, "original")
    compare_noncoherent(tree(original), config)
    pristine = {name: compile_unit(src, out, work, name, "original") for name in COMMANDS}
    for patch in (
        "0001-refuse-unverified-cp-fallback.patch",
        "0002-validate-cpif-noncoherent-memory.patch",
        "0003-disabled-akita-write-combine.patch",
    ):
        run(work, "patch", "-s", "--batch", "--fuzz=0", "-p1", "-i", HERE / patch)
    candidate = build_tree(src, work, "candidate")
    compare(tree(original), tree(candidate), config)
    print(
        "PASS  Two disabled DTBs differ in exactly nine memory cells. Both fallback matches remain."
    )
    for name in COMMANDS:
        off = compile_unit(src, out, work, name, "off")
        on = compile_unit(src, out, work, name, "study")
        marker = b"Akita CP study only" if "/cpif/" in name else b"unverified Akita CP fallback"
        require(marker in on.read_bytes() and marker not in off.read_bytes(), "guard mismatch")
        # Compare executable instructions separately. Kernel logging macros
        # can include source line numbers changed by a patch.
        for obj in (pristine[name], off):
            run(
                work,
                "llvm-objcopy",
                "--dump-section",
                ".text=" + obj.stem + ".text",
                obj,
                work / "discard.o",
            )
        require(
            digest(pristine[name].with_suffix(".text")) == digest(off.with_suffix(".text")),
            "default-off instruction drift in " + name,
        )
        print("PASS  AArch64 original, default-off and study objects for " + Path(name).name)
    mapper_fixture(src, work, pins)
    run(
        work,
        "cc",
        "-std=gnu11",
        "-Wall",
        "-Wextra",
        "-Werror",
        "-I",
        HERE / "shim",
        "-I",
        work,
        "-I",
        src / "scripts/dtc/libfdt",
        "-I",
        src / "drivers/soc/google/cpif/gs-include",
        HERE / "fixture.c",
        "-l:libfdt.so.1",
        "-o",
        work / "fixture",
    )
    run(work, work / "fixture", original, candidate)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    src, out = args.kernel.resolve(), args.out.resolve()
    with tempfile.TemporaryDirectory(prefix="akita-study-") as tmp:
        work = Path(tmp).resolve()
        require(
            not any(work.is_relative_to(root) for root in (src, out, ROOT)),
            "use an independent temporary directory",
        )
        study(src, out, work)
    print("PASS  Temporary files removed. No modules built or loaded.")


if __name__ == "__main__":
    main()
