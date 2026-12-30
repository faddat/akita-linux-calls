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
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parent
PACKAGE = Path("org/manjaro/mobile/chat")
SOURCE = ROOT / "src" / PACKAGE
TESTS = ROOT / "tests"
QR = ROOT / "qr"
CAMERA = QR / "camera"
VOICE = ROOT / "voice"
HOTSPOT = ROOT / "hotspot"
JAVA_PACKAGE = ".".join(PACKAGE.parts)
VOICE_PACKAGE = JAVA_PACKAGE + ".voice"
HOTSPOT_PACKAGE = JAVA_PACKAGE + ".hotspot"
HOTSPOT_VOICE_PACKAGE = HOTSPOT_PACKAGE + ".voice"
ZXING_BYTES = 630132
ZXING_SHA256 = "79f35eddfe9d72b3a0c84324a712d6fd4c14263e34cff15cb2ab1f3fad6e5392"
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


def verified_core(path):
    """Check and use the same snapshot. Never let a mutable input reach javac or D8."""
    if path is None:
        return None
    failure = "Expected the pinned com.google.zxing:core:3.6.0 JAR."
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as handle:
            meta = os.fstat(handle.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_size != ZXING_BYTES:
                raise SystemExit(failure)
            data = handle.read(ZXING_BYTES + 1)
    except OSError:
        raise SystemExit(failure) from None
    if len(data) != ZXING_BYTES or hashlib.sha256(data).hexdigest() != ZXING_SHA256:
        raise SystemExit(failure)
    return data


def host_checks(home, zxing, camera, voice=False, hotspot=False):
    classes = Path("host")
    javac(
        classes,
        ".",
        SOURCE / "Bridge.java",
        SOURCE / "Model.java",
        TESTS / "HostChecks.java",
        TESTS / "UiGuard.java",
        TESTS / "UiGuardChecks.java",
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
            *(["-DMM_VOICE"] if voice else []),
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
    run("java", "-cp", classes, "org.manjaro.mobile.chat.UiGuardChecks")

    if hotspot:
        tests = Path("hotspot-checks")
        javac(tests, str(PLATFORM), SOURCE / "Model.java", HOTSPOT / "HotspotDriver.java",
              HOTSPOT / "HotspotAddress.java", TESTS / "HotspotDriverChecks.java",
              TESTS / "HotspotAddressChecks.java")
        for check in ("HotspotAddressChecks", "HotspotDriverChecks"):
            run("java", "-cp", os.pathsep.join((str(tests), str(PLATFORM))), JAVA_PACKAGE + "." + check)
        if zxing:
            tests = Path("wifi-qr-checks")
            javac(tests, str(zxing), HOTSPOT / "qr/WifiCode.java", TESTS / "WifiCodeChecks.java")
            run("java", "-cp", str(tests) + os.pathsep + str(zxing), JAVA_PACKAGE + ".WifiCodeChecks")
            alternate = Path("wifi-no-qr-checks")
            javac(alternate, ".", HOTSPOT / "off/WifiCode.java")
            run("java", "-cp", str(alternate) + os.pathsep + str(tests), JAVA_PACKAGE + ".WifiCodeChecks", "off")

    if voice:
        tests = Path("voice-checks")
        javac(tests, ".", SOURCE / "Model.java", SOURCE / "FrameSlot.java",
              VOICE / "VoiceState.java", VOICE / "VoiceAudio.java",
              TESTS / "SyntheticVoice.java", TESTS / "VoiceChecks.java")
        run("java", "-cp", tests, "org.manjaro.mobile.chat.VoiceChecks")

    if zxing:
        tests = Path("qr-checks")
        scan = [CAMERA / "ScanFrame.java", CAMERA / "ScanGate.java",
                TESTS / "ScanChecks.java"] if camera else []
        javac(tests, str(zxing), SOURCE / "Model.java", QR / "QrCodec.java",
              QR / "QrGate.java", TESTS / "QrChecks.java", *scan)
        cp = str(tests) + os.pathsep + str(zxing)
        run("java", "-cp", cp, "org.manjaro.mobile.chat.QrChecks")
        if camera:
            run("java", "-cp", cp, "org.manjaro.mobile.chat.ScanChecks")


def camera_manifest(path=Path("AndroidManifest.xml")):
    """Derive the scanner manifest inside the disposable build directory only."""
    namespace = "http://schemas.android.com/apk/res/android"
    ET.register_namespace("android", namespace)
    android = "{" + namespace + "}"
    root = ET.parse(ROOT / "AndroidManifest.xml").getroot()
    application = root.find("application")
    if application is None:
        raise SystemExit("Missing application in AndroidManifest.xml")
    index = list(root).index(application)
    root.insert(index, ET.Element("uses-permission", {android + "name": "android.permission.CAMERA"}))
    for suffix in ("camera", "camera.any", "camera.autofocus"):
        root.insert(index, ET.Element("uses-feature", {
            android + "name": "android.hardware." + suffix,
            android + "required": "false",
        }))
    ET.SubElement(application, "activity", {
        android + "name": ".ScanActivity",
        android + "exported": "false",
        android + "configChanges": "orientation|screenSize|smallestScreenSize|keyboardHidden",
    })
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def min_api(hotspot):
    return "33" if hotspot else "26"


def _variant_manifest(path, *, camera, voice, hotspot):
    """Keep the JNI names but isolate installation, data and permissions."""
    namespace = "http://schemas.android.com/apk/res/android"
    ET.register_namespace("android", namespace)
    android = "{" + namespace + "}"
    source = camera_manifest(path) if camera else ROOT / "AndroidManifest.xml"
    root = ET.parse(source).getroot()
    package = HOTSPOT_VOICE_PACKAGE if voice else HOTSPOT_PACKAGE
    root.set("package", package if hotspot else VOICE_PACKAGE)
    application = root.find("application")
    label = "Manjaro Mobile Chat" + (" Hotspot" if hotspot else "") + (" Voice" if voice else "")
    application.set(android + "label", label)
    for activity in application.findall("activity"):
        name = activity.get(android + "name")
        if name.startswith("."):
            activity.set(android + "name", JAVA_PACKAGE + name)
    index = list(root).index(application)
    if voice:
        root.insert(index, ET.Element("uses-permission", {
            android + "name": "android.permission.RECORD_AUDIO",
        }))
        root.insert(index, ET.Element("uses-feature", {
            android + "name": "android.hardware.microphone", android + "required": "false",
        }))
    if hotspot:
        root.find("uses-sdk").set(android + "minSdkVersion", min_api(True))
        root.insert(index, ET.Element("uses-permission", {
            android + "name": "android.permission.NEARBY_WIFI_DEVICES",
            android + "usesPermissionFlags": "neverForLocation",
        }))
        root.insert(index, ET.Element("uses-permission", {
            android + "name": "android.permission.CHANGE_WIFI_STATE",
        }))
        root.insert(index, ET.Element("uses-feature", {
            android + "name": "android.hardware.wifi", android + "required": "false",
        }))
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def voice_manifest(path=Path("AndroidManifest.xml"), camera=False):
    return _variant_manifest(path, camera=camera, voice=True, hotspot=False)


def hotspot_manifest(path=Path("AndroidManifest.xml"), camera=False, voice=False):
    return _variant_manifest(path, camera=camera, voice=voice, hotspot=True)


def _test_manifest(path, package, *, hotspot):
    root = ET.parse(TESTS / "AndroidManifest.xml").getroot()
    android = "{http://schemas.android.com/apk/res/android}"
    root.set("package", package + ".tests")
    if hotspot:
        root.find("uses-sdk").set(android + "minSdkVersion", min_api(True))
    for runner in root.findall("instrumentation"):
        runner.set(android + "targetPackage", package)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return path


def voice_test_manifest(path):
    return _test_manifest(path, VOICE_PACKAGE, hotspot=False)


def hotspot_test_manifest(path, voice=False):
    return _test_manifest(path, HOTSPOT_VOICE_PACKAGE if voice else HOTSPOT_PACKAGE, hotspot=True)


def check_voice_archive(library):
    symbols = subprocess.check_output(
        [toolchain() / "llvm-nm", "-g", "--defined-only", "-j", library],
        stderr=subprocess.DEVNULL,
    )
    if b"mm_voice_version" not in symbols.splitlines():
        raise SystemExit("--voice requires a Rust archive built with --features voice.")


def app(name, manifest, sources, test=False, zxing=None, voice=False, hotspot=False):
    base = Path(name + "-base.apk")
    classes = Path(name + "-classes")
    extra = []
    cp = str(PLATFORM)
    if zxing:
        cp += os.pathsep + str(zxing)
    if test:
        cp += os.pathsep + "app-classes"
    else:
        run(BT / "aapt2", "compile", "--dir", ROOT / "res", "-o", "res.zip")
        extra = ["--java", "generated", "res.zip"]
        if voice or hotspot:
            extra += ["--custom-package", JAVA_PACKAGE]
        sources.append(Path("generated") / PACKAGE / "R.java")
    run(
        BT / "aapt2", "link", "-o", base, "--manifest", manifest, "-I", PLATFORM, *extra
    )
    javac(classes, cp, *sources)
    if voice:
        # Also check the alternate test adapter against the full Activity.
        # This output is deliberately outside the packaged classes directory.
        synthetic = [s for s in sources if s != VOICE / "VoiceDevice.java"]
        javac(Path("synthetic-checks"), cp, *synthetic, TESTS / "SyntheticVoice.java")
    jar = name + ".jar"
    run("jar", "--create", "--file", jar, "-C", classes, ".")
    dex = Path(name + "-dex")
    dex.mkdir()
    libs = ["--classpath", "app.jar"] if test else []
    jars = [jar, zxing] if zxing else [jar]
    run(BT / "d8", "--min-api", min_api(hotspot), "--lib", PLATFORM, *libs, "--output", dex, *jars)
    if list(dex.glob("*.dex")) != [dex / "classes.dex"]:
        raise SystemExit("Expected a single DEX file.")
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
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--zxing-core", type=Path, metavar="JAR",
                        help="Enable private QR testing with a verified local ZXing Core 3.6.0 JAR.")
    parser.add_argument("--qr-camera", action="store_true",
                        help="Opt into a live Camera2 scanner. Requires --zxing-core.")
    parser.add_argument("--voice", action="store_true",
                        help="Separate app with foreground calls and opt-in relay tests. Requires a voice-enabled archive.")
    parser.add_argument("--hotspot", action="store_true",
                        help="Separate Android 13+ app with optional local-only Wi-Fi hotspot sharing.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--library", type=Path)
    mode.add_argument("--check-only", action="store_true")
    mode.add_argument("--host-tests", action="store_true")
    args = parser.parse_args()
    if args.qr_camera and not args.zxing_core:
        parser.error("--qr-camera requires --zxing-core JAR")
    os.umask(0o077)
    core_bytes = verified_core(args.zxing_core)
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
        zxing = None
        if core_bytes:
            zxing = Path("core-3.6.0.jar")
            zxing.write_bytes(core_bytes)
            zxing.chmod(0o400)
            print("Private QR test build with verified ZXing Core 3.6.0")
        if library and args.voice:
            check_voice_archive(library)
        host_checks(home, zxing, args.qr_camera, args.voice, args.hotspot)
        if args.host_tests:
            return
        clang = toolchain() / f"aarch64-linux-android{min_api(args.hotspot)}-clang"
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
                *(["-DMM_VOICE"] if args.voice else []),
                "-c",
                ROOT / "bridge.c",
                "-o",
                name + ".o",
            )
        optional = sorted(QR.glob("*.java")) if zxing else [QR / "off" / "QrFeature.java"]
        sources = sorted(SOURCE.glob("*.java"))
        manifest = ROOT / "AndroidManifest.xml"
        test_manifest = TESTS / "AndroidManifest.xml"
        if args.qr_camera:
            optional.remove(QR / "ScanOption.java")
            optional.extend(sorted(CAMERA.glob("*.java")))
            if not (args.voice or args.hotspot):
                manifest = camera_manifest()
            print("Opt-in camera scanner included")
        if args.voice:
            sources.remove(SOURCE / "VoiceFeature.java")
            optional.extend(sorted(VOICE.glob("*.java")))
        if args.voice or args.hotspot:
            Path("test").mkdir()
            test_manifest = Path("test/AndroidManifest.xml")
        if args.hotspot:
            implementations = sorted(HOTSPOT.glob("*.java"))
            wifi_code = HOTSPOT / ("qr" if zxing else "off") / "WifiCode.java"
            scanner = HOTSPOT / ("scan" if args.qr_camera else "off") / "HotspotScanner.java"
            if (SOURCE / "HotspotFeature.java" not in sources
                    or HOTSPOT / "HotspotFeature.java" not in implementations
                    or HOTSPOT / "WifiCode.java" in implementations or not wifi_code.is_file()
                    or HOTSPOT / "HotspotScanner.java" in implementations or not scanner.is_file()):
                raise SystemExit("Missing hotspot feature sources.")
            sources.remove(SOURCE / "HotspotFeature.java")
            optional.extend(implementations)
            optional.extend((wifi_code, scanner))
            manifest = hotspot_manifest(camera=args.qr_camera, voice=args.voice)
            test_manifest = hotspot_test_manifest(test_manifest, voice=args.voice)
            print("Opt-in hotspot app", HOTSPOT_VOICE_PACKAGE if args.voice else HOTSPOT_PACKAGE)
        elif args.voice:
            manifest = voice_manifest(camera=args.qr_camera)
            test_manifest = voice_test_manifest(test_manifest)
            print("Opt-in foreground voice app", VOICE_PACKAGE)
        main_apk = app(
            "app", manifest, sources + optional,
            zxing=zxing, voice=args.voice, hotspot=args.hotspot,
        )
        test_apk = app(
            "smoke",
            test_manifest,
            [TESTS / "Smoke.java", TESTS / "TestPeer.java",
             TESTS / "UiGuard.java", TESTS / "UiSmoke.java"],
            test=True, hotspot=args.hotspot,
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
