#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Offline Swift ↔ JNI bridge test on Apple Silicon macOS with a trusted archive."""

import argparse
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CHAT = HERE.parents[1]
JAVA = CHAT / "android/src/org/manjaro/mobile/chat/Bridge.java"


def compile_clients(archive, jdk, work, env):
    link = [
        archive,
        "-framework",
        "CoreFoundation",
        "-framework",
        "Foundation",
        "-framework",
        "Security",
        "-framework",
        "SystemConfiguration",
        "-lobjc",
        "-liconv",
        "-lresolv",
    ]
    target = ["-target", "arm64-apple-macosx14.0"]
    tool = ["xcrun", "--sdk", "macosx"]
    run = dict(cwd=work, env=env, check=True, timeout=120)
    subprocess.run(
        [
            jdk / "bin/javac",
            "-encoding",
            "UTF-8",
            "-d",
            work,
            JAVA,
            HERE / "JavaPeer.java",
        ],
        **run,
    )
    subprocess.run(
        [
            *tool,
            "clang",
            *target,
            "-dynamiclib",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-I",
            jdk / "include",
            "-I",
            jdk / "include/darwin",
            CHAT / "android/bridge.c",
            *link,
            "-o",
            work / "libmobile_chat.dylib",
        ],
        **run,
    )
    subprocess.run(
        [
            *tool,
            "swiftc",
            *target,
            "-swift-version",
            "6",
            "-parse-as-library",
            "-module-cache-path",
            work / "swift-cache",
            "-import-objc-header",
            CHAT / "mm_chat.h",
            CHAT / "apple/State.swift",
            CHAT / "apple/Bridge.swift",
            HERE / "Loopback.swift",
            *link,
            "-o",
            work / "fixture",
        ],
        **run,
    )


def run(args):
    if sys.platform != "darwin" or platform.machine() != "arm64":
        raise ValueError("Apple Silicon macOS required")
    archive = args.archive.resolve(strict=True)
    jdk = args.jdk or Path(
        subprocess.check_output(
            ["/usr/libexec/java_home", "-a", "arm64"], text=True
        ).strip()
    )
    jdk = jdk.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="bridge-") as directory:
        work = Path(directory).resolve()
        env = {
            "PATH": os.defpath,
            "HOME": str(work),
            "TMPDIR": str(work),
            "CLANG_MODULE_CACHE_PATH": str(work / "clang-cache"),
            "RUST_LOG": "off",
            "RUST_BACKTRACE": "0",
        }
        if "DEVELOPER_DIR" in os.environ:
            env["DEVELOPER_DIR"] = os.environ["DEVELOPER_DIR"]
        compile_clients(archive, jdk, work, env)
        for _ in range(args.repeat):
            # Private pipes carry only test data. Report no identities, invites or text.
            subprocess.run(
                [work / "fixture", jdk / "bin/java"],
                cwd=work,
                env=env,
                timeout=60,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
    print(
        f"PASS macOS Swift ↔ Java/JNI ({args.repeat} runs), consent, UTF-8, delivery and reconnect"
    )


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "archive", type=Path, help="mac/libmm_chat.a from the macOS polling build"
    )
    parser.add_argument(
        "--jdk", type=Path, help="ARM64 JDK home with javac and JNI headers"
    )
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("Choose a positive run count")
    try:
        run(args)
    except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        sys.exit(f"FAIL macOS Swift ↔ Java/JNI ({type(exc).__name__})")


if __name__ == "__main__":
    main()
