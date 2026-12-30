#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build without Gradle, downloads, installation, existing keys or device access."""

import argparse
import hashlib
import os
from pathlib import Path
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
PACKAGE = Path("org/manjaro/mobile/chat")
SOURCE = ROOT / "src" / PACKAGE
TESTS = ROOT / "tests"
SDK = Path(
    os.environ.get("ANDROID_HOME", "/opt/homebrew/share/android-commandlinetools")
).resolve()
BT = SDK / "build-tools" / "36.0.0"
PLATFORM = SDK / "platforms" / "android-36" / "android.jar"


def run(*args):
    subprocess.run(args, check=True, stdin=subprocess.DEVNULL)


def private_folder(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.lstat()
    if (
        not stat.S_ISDIR(st.st_mode)
        or st.st_uid != os.getuid()
        or stat.S_IMODE(st.st_mode) != 0o700
    ):
        raise SystemExit(
            "Use a private output directory owned by this user with mode 0700."
        )
    return path.resolve()


def toolchain():
    host = "darwin-x86_64" if sys.platform == "darwin" else "linux-x86_64"
    return SDK / "ndk" / "28.2.13676358" / "toolchains/llvm/prebuilt" / host / "bin"


def java_home():
    if "JAVA_HOME" in os.environ:
        return Path(os.environ["JAVA_HOME"])
    if sys.platform == "darwin":
        return Path(
            subprocess.check_output(["/usr/libexec/java_home"], text=True).strip()
        )
    return Path(shutil.which("javac")).resolve().parents[1]


def javac(classes, cp, *sources):
    classes.mkdir()
    run(
        "javac",
        "--release",
        "8",
        "-proc:none",
        "-Xlint:-options",
        "-encoding",
        "UTF-8",
        "-cp",
        cp,
        "-d",
        classes,
        *sources,
    )


def host_checks(home):
    classes = Path("host")
    javac(
        classes,
        ".",
        SOURCE / "Bridge.java",
        SOURCE / "Model.java",
        TESTS / "HostChecks.java",
        TESTS / "TestPeer.java",
    )
    mac = sys.platform == "darwin"
    inc = home / "include"
    for name, options in (("mobile_chat", []), ("mm_test_peer", ["-DMM_TEST_PEER"])):
        target = classes / ("lib" + name + (".dylib" if mac else ".so"))
        run(
            "cc",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fPIC",
            "-fvisibility=hidden",
            "-dynamiclib" if mac else "-shared",
            "-I",
            inc,
            "-I",
            inc / ("darwin" if mac else "linux"),
            *options,
            ROOT / "bridge.c",
            TESTS / "mock_core.c",
            "-o",
            target,
        )
    run(
        "java",
        "-Djava.library.path=host",
        "-cp",
        classes,
        "org.manjaro.mobile.chat.HostChecks",
    )


def app(name, manifest, sources, test=False):
    base = Path(name + "-base.apk")
    classes = Path(name + "-classes")
    extra = []
    cp = str(PLATFORM)
    if test:
        cp += os.pathsep + "app-classes"
    else:
        run(BT / "aapt2", "compile", "--dir", ROOT / "res", "-o", "res.zip")
        extra = ["--java", "generated", "res.zip"]
        sources.append(Path("generated") / PACKAGE / "R.java")
    run(
        BT / "aapt2", "link", "-o", base, "--manifest", manifest, "-I", PLATFORM, *extra
    )
    javac(classes, cp, *sources)
    jar = name + ".jar"
    run("jar", "--create", "--file", jar, "-C", classes, ".")
    dex = Path(name + "-dex")
    dex.mkdir()
    libs = ["--classpath", "app.jar"] if test else []
    run(BT / "d8", "--min-api", "26", "--lib", PLATFORM, *libs, "--output", dex, jar)
    with zipfile.ZipFile(base, "a") as archive:
        archive.write(
            dex / "classes.dex", "classes.dex", compress_type=zipfile.ZIP_DEFLATED
        )
    return base


def sign(base, filename, path):
    aligned = filename + ".aligned"
    run(BT / "zipalign", "-P", "16", "-f", "4", base, aligned)
    signed = path / filename
    run(
        BT / "apksigner",
        "sign",
        "--ks",
        "throwaway.p12",
        "--ks-pass",
        "env:MM_PASSWORD",
        "--ks-key-alias",
        "debug",
        "--v4-signing-enabled",
        "false",
        "--out",
        signed,
        aligned,
    )
    run(BT / "apksigner", "verify", signed)
    run(BT / "zipalign", "-c", "-P", "16", "4", signed)
    print(hashlib.sha256(signed.read_bytes()).hexdigest(), signed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--library", type=Path)
    mode.add_argument("--check-only", action="store_true")
    mode.add_argument("--host-tests", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    output = private_folder(args.output)
    library = args.library.resolve(strict=True) if args.library else None
    if library:
        with library.open("rb") as archive:
            if archive.read(8) != b"!<arch>\n":
                raise SystemExit("Expected a self-contained Rust static archive.")
    home = java_home().resolve()
    with tempfile.TemporaryDirectory(dir=output, prefix="build-") as workspace:
        os.chdir(workspace)
        os.environ.update(
            HOME=workspace,
            TMPDIR=workspace,
            ANDROID_USER_HOME=workspace,
            JAVA_HOME=str(home),
            PATH=str(home / "bin") + os.pathsep + os.environ["PATH"],
            JAVA_TOOL_OPTIONS="-Duser.home=. -Djava.io.tmpdir=. --enable-native-access=ALL-UNNAMED",
            CLANG_MODULE_CACHE_PATH=workspace + "/modules",
        )
        host_checks(home)
        if args.host_tests:
            return
        clang = toolchain() / "aarch64-linux-android26-clang"
        for name, options in (
            ("mobile_chat", []),
            ("mm_test_peer", ["-DMM_TEST_PEER"]),
        ):
            run(
                clang,
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-fPIC",
                "-O2",
                "-fvisibility=hidden",
                *options,
                "-c",
                ROOT / "bridge.c",
                "-o",
                name + ".o",
            )
        main_apk = app(
            "app", ROOT / "AndroidManifest.xml", sorted(SOURCE.glob("*.java"))
        )
        test_apk = app(
            "smoke",
            TESTS / "AndroidManifest.xml",
            [TESTS / "Smoke.java", TESTS / "TestPeer.java"],
            test=True,
        )
        if args.check_only:
            print(
                "Java, resources, DEX and AArch64 JNI object compiled. No APK signed."
            )
            return
        for name, cls, apk in (
            ("mobile_chat", "Bridge", main_apk),
            ("mm_test_peer", "TestPeer", test_apk),
        ):
            so = Path("lib" + name + ".so")
            run(
                clang,
                "-shared",
                "-Wl,--no-undefined,--exclude-libs,ALL,-z,max-page-size=16384",
                "-Wl,-z,relro,-z,now,-z,noexecstack,--gc-sections,-soname," + so.name,
                name + ".o",
                library,
                "-llog",
                "-landroid",
                "-ldl",
                "-lm",
                "-o",
                so,
            )
            run(toolchain() / "llvm-strip", "--strip-unneeded", so)
            symbols = subprocess.check_output(
                [toolchain() / "llvm-nm", "-D", "--defined-only", so], text=True
            )
            expected = {
                f"Java_org_manjaro_mobile_chat_{cls}_{fn}"
                for fn in ("start", "command", "poll", "stop")
            }
            if {
                line.split()[-1] for line in symbols.splitlines() if line.strip()
            } != expected:
                raise SystemExit("Unexpected JNI export surface.")
            with zipfile.ZipFile(apk, "a") as package:
                package.write(
                    so, "lib/arm64-v8a/" + so.name, compress_type=zipfile.ZIP_STORED
                )
        os.environ["MM_PASSWORD"] = secrets.token_hex(32)
        run(
            "keytool",
            "-genkeypair",
            "-keystore",
            "throwaway.p12",
            "-storetype",
            "PKCS12",
            "-storepass:env",
            "MM_PASSWORD",
            "-alias",
            "debug",
            "-keyalg",
            "RSA",
            "-keysize",
            "3072",
            "-validity",
            "365",
            "-dname",
            "CN=Manjaro Mobile Chat Disposable Debug",
        )
        destination = Path(tempfile.mkdtemp(dir=output, prefix="debug-"))
        sign(main_apk, "manjaro-mobile-chat.apk", destination)
        sign(test_apk, "manjaro-mobile-chat-tests.apk", destination)


if __name__ == "__main__":
    main()
