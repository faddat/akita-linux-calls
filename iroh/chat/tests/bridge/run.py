#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Swift ↔ JNI on Apple Silicon macOS. Defaults to local loopback."""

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


def compile_clients(archive, jdk, work, env, *, voice=False):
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
    run = dict(
        cwd=work,
        env=env,
        check=True,
        timeout=120,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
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
            *(["-DMM_VOICE"] if voice else []),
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
            *(["-DMM_VOICE", "-Xcc", "-DMM_VOICE"] if voice else []),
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
            ["/usr/libexec/java_home", "-a", "arm64"],
            text=True,
            stderr=subprocess.DEVNULL,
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
        compile_clients(archive, jdk, work, env, voice=args.voice)
        command = [work / "fixture", jdk / "bin/java"]
        if args.voice:
            command.append("--voice")
        if args.use_public_relays:
            command.append("--use-public-relays")
        if args.peer:
            command.append("--peer")
        if args.require_direct:
            command.append("--require-direct")
        timeout = 120 if args.use_public_relays else 60
        if args.peer:
            # Two accepted connections, each with a fresh route negotiation.
            timeout += 2 * (30 + 25)
        for _ in range(args.repeat):
            # Private pipes carry only test data. Report no identities, invites or text.
            subprocess.run(
                command,
                cwd=work,
                env=env,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=True,
            )
    mode = "public relay" if args.use_public_relays else "loopback"
    if args.peer:
        mode = (
            "Internet peer, direct required" if args.require_direct else "Internet peer"
        )
    extra = ", synthetic voice and hangup" if args.voice else ""
    runs = "1 run" if args.repeat == 1 else f"{args.repeat} runs"
    print(
        f"PASS macOS Swift ↔ Java/JNI ({mode}, {runs}), "
        f"consent, UTF-8, delivery and reconnect{extra}"
    )


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "archive", type=Path, help="mac/libmm_chat.a from the macOS polling build"
    )
    parser.add_argument(
        "--jdk", type=Path, help="ARM64 JDK home with javac and JNI headers"
    )
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument(
        "--voice",
        action="store_true",
        help="Require a voice archive and test synthetic calls without audio devices",
    )
    parser.add_argument(
        "--use-public-relays",
        action="store_true",
        help="Contact n0 public relays, exposing IP, temporary endpoint IDs and traffic metadata",
    )
    parser.add_argument(
        "--peer",
        action="store_true",
        help="Also allow direct address exchange after consent (requires --use-public-relays)",
    )
    parser.add_argument(
        "--require-direct",
        action="store_true",
        help="Require both endpoints to report a direct route in each chat (requires --peer)",
    )
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("Choose a positive run count")
    if args.peer and not args.use_public_relays:
        parser.error("--peer requires --use-public-relays")
    if args.require_direct and not args.peer:
        parser.error("--require-direct requires --peer")
    try:
        run(args)
    except (OSError, ValueError, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        sys.exit(f"FAIL macOS Swift ↔ Java/JNI ({type(exc).__name__})")


if __name__ == "__main__":
    main()
