#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the Android activity under Robolectric against a Mac SwiftUI window."""

import argparse
from contextlib import contextmanager
import importlib.util
import os
from pathlib import Path
import platform
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
CHAT = HERE.parents[1]
ANDROID = CHAT / "android"
PACKAGE = Path("org/manjaro/mobile/chat")
spec = importlib.util.spec_from_file_location("fixtures", HERE / "fixtures.py")
fixtures = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixtures)


def interrupt(*_):
    raise KeyboardInterrupt


def require(condition, message):
    if not condition:
        raise ValueError(message)


def classpath(source, work):
    # Load only named, verified files from the dependency lock. The JVM never
    # uses the input directory as a wildcard class path.
    sdk = work / "sdk"
    libraries = work / "libraries"
    sdk.mkdir()
    libraries.mkdir()
    for name, size, digest, _ in fixtures.artifacts():
        dest = (sdk if name.startswith("android-all-") else libraries) / name
        fixtures.verified(source / name, size, digest)
        shutil.copyfile(source / name, dest)
        fixtures.verified(dest, size, digest)
        if dest.suffix == ".aar":
            with zipfile.ZipFile(dest) as aar:
                dest.with_suffix(".jar").write_bytes(aar.read("classes.jar"))
    return libraries, sdk


def command(args, env, work, timeout=100, *, private=False):
    # Keep Java, the Swift peer, and any tools they start in one process group.
    # Timeout, interrupt and unsuccessful teardown must not leave a listener.
    with subprocess.Popen(
        args,
        cwd=work,
        env=env,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if private else None,
        stderr=subprocess.STDOUT if private else None,
    ) as proc:
        try:
            output, _ = proc.communicate(timeout=timeout)
        finally:
            if proc.poll() is None or proc.returncode:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
    if private:
        if proc.returncode != 0 or b"OK (1 test)" not in output.splitlines():
            # Only emit fixed checkpoints, not framework logs or peer data.
            labels = [
                m.decode()
                for m in output.splitlines()
                if m
                in (
                    b"cancel",
                    b"denied",
                    b"scan",
                    b"setup",
                    b"import",
                    b"sharing",
                    b"QR",
                    b"decline",
                    b"outgoing",
                    b"incoming",
                    b"mic denied",
                    b"mic granted",
                    b"quick cancel",
                    b"declined call",
                    b"audio started",
                    b"audio matched",
                    b"audio muted",
                    b"audio resumed",
                    b"audio ended",
                    b"restart",
                )
            ]
            raise ValueError(
                "Activity failed. Last checkpoint "
                + (labels[-1] if labels else "launch")
            )
    else:
        require(proc.returncode == 0, f"Build failed in {Path(args[0]).name}")


def resources(args, env, work, platform_jar):
    tools = args.sdk / "build-tools/36.0.0"
    manifest = ANDROID / "AndroidManifest.xml"
    if args.qr_camera or args.voice or args.hotspot:
        spec = importlib.util.spec_from_file_location("app_builder", ANDROID / "build-offline.py")
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        manifest = work / "AndroidManifest.xml"
        if args.hotspot:
            manifest = builder.hotspot_manifest(manifest, camera=args.qr_camera, voice=args.voice)
        elif args.voice:
            manifest = builder.voice_manifest(manifest, camera=args.qr_camera)
        else:
            manifest = builder.camera_manifest(manifest)
    command(
        [tools / "aapt2", "compile", "--dir", ANDROID / "res", "-o", "res.zip"],
        env,
        work,
    )
    base = work / "resources.apk"
    command(
        [
            tools / "aapt2",
            "link",
            "-o",
            base,
            "--manifest",
            manifest,
            "-I",
            platform_jar,
            "--java",
            "generated",
            *(["--custom-package", "org.manjaro.mobile.chat"] if args.voice or args.hotspot else []),
            "res.zip",
        ],
        env,
        work,
    )
    # Use the locally generated resource APK after checking the supplied APK.
    # No DEX or shared object from the APK is ever loaded in this test.
    with zipfile.ZipFile(base) as expected, zipfile.ZipFile(args.apk) as supplied:
        for name in expected.namelist():
            info = supplied.getinfo(name)
            require(
                supplied.namelist().count(name) == 1
                and info.file_size == expected.getinfo(name).file_size
                and supplied.read(info) == expected.read(name),
                "APK resource mismatch",
            )
    settings = work / "classes/com/android/tools/test_config.properties"
    settings.parent.mkdir(parents=True)
    settings.write_text(
        f"android_resource_apk={base}\nandroid_merged_manifest={manifest}\n"
        "android_custom_package=org.manjaro.mobile.chat\n",
        encoding="ascii",
    )


def build(args, env, work):
    libraries, sdk = classpath(args.deps, work)
    platform_jar = args.sdk / "platforms/android-36/android.jar"
    resources(args, env, work, platform_jar)
    javac = args.jdk / "bin/javac"
    sources = [
        *sorted((ANDROID / "src" / PACKAGE).glob("*.java")),
        *sorted((ANDROID / "qr").glob("*.java")),
        work / "generated" / PACKAGE / "R.java",
    ]
    checks = [HERE / "LocalActivityTest.java"]
    if args.hotspot:
        sources.remove(ANDROID / "src" / PACKAGE / "HotspotFeature.java")
        sources.extend(sorted((ANDROID / "hotspot").glob("*.java")))
        sources.append(ANDROID / "hotspot/qr/WifiCode.java")
        sources.append(ANDROID / "hotspot" / ("scan" if args.qr_camera else "off") / "HotspotScanner.java")
        checks.insert(0, HERE / "HotspotActivityTest.java")
        if args.qr_camera:
            checks.insert(0, HERE / "HotspotScanTest.java")
    if args.qr_camera:
        sources.remove(ANDROID / "qr/ScanOption.java")
        sources.extend(sorted((ANDROID / "qr/camera").glob("*.java")))
        if not args.voice:
            checks.append(HERE / "CameraActivityTest.java")
    if args.voice:
        sources.remove(ANDROID / "src" / PACKAGE / "VoiceFeature.java")
        sources.extend(
            path for path in sorted((ANDROID / "voice").glob("*.java"))
            if path.name != "VoiceDevice.java"
        )
        sources.append(ANDROID / "tests/SyntheticVoice.java")
        checks.append(HERE / "RelayVoiceActivityTest.java")
        checks.append(HERE / "VoiceActivityTest.java")
    cp = f"classes:{libraries}/*:{platform_jar}"
    common = ["-proc:none", "-encoding", "UTF-8", "-d", "classes"]
    command(
        [
            javac,
            *common,
            "--release",
            "11",
            "-cp",
            f"{platform_jar}:{libraries}/core-3.6.0.jar",
            *sources,
        ],
        env,
        work,
    )
    command([javac, *common, "-cp", cp, *checks], env, work)
    command(
        [
            "xcrun",
            "--sdk",
            "macosx",
            "clang",
            "-target",
            "arm64-apple-macosx14.0",
            "-dynamiclib",
            "-Wall",
            "-Wextra",
            "-Werror",
            *(["-DMM_VOICE"] if args.voice else []),
            "-I",
            args.jdk / "include",
            "-I",
            args.jdk / "include/darwin",
            ANDROID / "bridge.c",
            args.libs / "mac/libmm_chat.a",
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
            "-o",
            work / "libmobile_chat.dylib",
        ],
        env,
        work,
    )
    command(
        [CHAT / "apple/build.sh", *(["--voice"] if args.voice else []),
         "window-peer", args.libs, work], env, work, 240,
    )
    print(
        "Verified fixture dependencies and matching APK resources. Both peers built.",
        flush=True,
    )
    return [
        args.jdk / "bin/java",
        # Robolectric moves the descriptor when the content provider hands
        # the PNG to Android. Open java.io only in this fixture JVM.
        "--add-opens=java.base/java.io=ALL-UNNAMED",
        # The legacy graphics shadow omits outMimeType on bounds-only
        # decodes. Exercise the real PNG decoder and the app's MIME guard.
        "-Drobolectric.graphicsMode=NATIVE",
        "-Xmx1300m",
        "-Djava.awt.headless=true",
        "-Drobolectric.offline=true",
        f"-Drobolectric.dependency.dir={sdk}",
        f"-Djava.library.path={work}",
        f"-Dmac.peer={work / 'window-peer'}",
        "-cp",
        cp,
        "org.junit.runner.JUnitCore",
        "org.manjaro.mobile.chat." + checks[-1].stem,
    ]


@contextmanager
def isolated(work):
    with tempfile.TemporaryDirectory(dir=work) as folder:
        home = Path(folder).resolve()
        yield (
            home,
            {
                "PATH": os.defpath,
                "HOME": folder,
                "CFFIXED_USER_HOME": folder,
                "TMPDIR": folder,
                "LC_ALL": "en_US.UTF-8",
                "CLANG_MODULE_CACHE_PATH": str(work / "clang-modules"),
            },
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("deps", "libs", "apk", "jdk", "sdk"):
        parser.add_argument(
            "--" + option, type=lambda s: Path(s).resolve(strict=True), required=True
        )
    parser.add_argument("--repeat", type=int, choices=range(1, 11), default=1)
    parser.add_argument("--qr-camera", action="store_true", help="Check scanner APK with synthetic frames")
    parser.add_argument("--voice", action="store_true", help="Exercise both call directions with synthetic audio")
    parser.add_argument("--hotspot", action="store_true", help="Also simulate a local-only Wi-Fi hotspot")
    args = parser.parse_args()
    require(
        sys.platform == "darwin" and platform.machine() == "arm64" and os.getuid() != 0,
        "Use an unprivileged Apple Silicon Mac",
    )
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.signal(signal.SIGTERM, interrupt)
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory).resolve()
        for path in (work, HERE, args.sdk):
            require(
                str(path).isascii() and not any(s in str(path) for s in ":\r\n\\"),
                "Use ordinary ASCII paths without colons for the test classpath",
            )
        with isolated(work) as (_, env):
            java = build(args, env, work)
        if args.voice:
            # Check the Internet opt-in with a simulated session in a
            # separate process. Never connect this harness to a relay.
            with isolated(work) as (home, env):
                command(
                    [java[0], f"-Djava.io.tmpdir={home}", f"-Duser.home={home}",
                     *java[1:-1], "org.manjaro.mobile.chat.RelayVoiceActivityTest"],
                    env, work, 90, private=True,
                )
                print("PASS. Relay call consent and reset in a simulated Android activity.", flush=True)
        if args.hotspot:
            test = "HotspotScanTest" if args.qr_camera else "HotspotActivityTest"
            with isolated(work) as (home, env):
                command(
                    [java[0], f"-Djava.io.tmpdir={home}", f"-Duser.home={home}",
                     *java[1:-1], "org.manjaro.mobile.chat." + test],
                    env, work, 90, private=True,
                )
                method = ", in-app scanner" if args.qr_camera else ""
                print(f"PASS. Simulated Android hotspot, permission, Wi-Fi QR{method} and shutdown.", flush=True)
        # Calling onRequestPermissionsResult directly in Robolectric does
        # not reset the framework's pending-request flag. Keep the denial
        # and grant paths in fresh processes, one mock prompt per activity.
        total = args.repeat * (2 if args.voice else 1)
        for run in range(total):
            grant = args.voice and run % 2 == 1
            with isolated(work) as (home, env):
                command(
                    [
                        java[0],
                        *(["-Dvoice.promptGrant=true"] if grant else []),
                        f"-Djava.io.tmpdir={home}",
                        f"-Duser.home={home}",
                        *java[1:],
                    ],
                    env,
                    work,
                    90,
                    private=True,
                )
                method = "cancel, denial and synthetic scan" if args.qr_camera else "two-way QR import"
                if args.voice:
                    permission = "prompt grant" if grant else "denial and later settings grant"
                    method = (f"two-way QR import, mock mic {permission}, quick cancel, two synthetic calls, "
                              "one-way mute and resume, loss of foreground")
                print(
                    f"PASS {run + 1}/{total}. Android activity and SwiftUI, {method}, decline, "
                    "two dial directions, four receipts, foreground restart.",
                    flush=True,
                )


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        ValueError,
        KeyError,
        subprocess.TimeoutExpired,
        zipfile.BadZipFile,
        KeyboardInterrupt,
    ) as exc:
        sys.exit(str(exc) if isinstance(exc, ValueError) else "Activity check stopped.")
