# SPDX-License-Identifier: GPL-2.0-only
"""Inspect disposable Android manifests and synthetic tool invocations, without an SDK."""
from contextlib import chdir, redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
from itertools import product
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET


SOURCE = Path(__file__).resolve().parents[1] / "chat/android/build-offline.py"
spec = importlib.util.spec_from_file_location("chat_android_builder", SOURCE)
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)
ANDROID = "{http://schemas.android.com/apk/res/android}"
JAVA = "org.manjaro.mobile.chat"


class HotspotBuild(unittest.TestCase):
    def setUp(self):
        self.work = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(io.StringIO()))
        self.enterContext(patch.object(builder.subprocess, "Popen", side_effect=AssertionError("no commands")))
        self.enterContext(patch.object(builder, "java_home", return_value=self.work))
        self.enterContext(patch.object(builder, "toolchain", return_value=self.work))
        self.enterContext(patch.object(builder, "host_checks"))
        self.enterContext(patch.object(builder.zipfile, "ZipFile"))
        self.enterContext(patch.object(builder, "sign", side_effect=AssertionError("no signing")))
        self.enterContext(patch.object(builder, "run", side_effect=self.record))
        self.core = self.work / "fixture.jar"
        self.core.write_bytes(b"synthetic fixture")
        self.enterContext(patch.object(builder, "ZXING_BYTES", self.core.stat().st_size))
        self.enterContext(patch.object(builder, "ZXING_SHA256", hashlib.sha256(self.core.read_bytes()).hexdigest()))
        for kind, files in (
            ("SOURCE", ("MainActivity", "HotspotFeature", "VoiceFeature")),
            ("HOTSPOT", ("HotspotFeature", "Sharing")),
            ("VOICE", ("VoiceFeature", "VoiceDevice")),
            ("QR", ("QrFeature", "ScanOption")),
            ("CAMERA", ("ScanActivity", "ScanOption")),
        ):
            folder = self.work / kind
            folder.mkdir()
            self.enterContext(patch.object(builder, kind, folder))
            for name in files:
                (folder / (name + ".java")).touch()
        for variant in ("off", "qr"):
            folder = builder.HOTSPOT / variant
            folder.mkdir()
            (folder / "WifiCode.java").touch()
            (folder / "Unrelated.java").touch()
        (builder.HOTSPOT / "scan").mkdir()
        for variant in ("off", "scan"):
            (builder.HOTSPOT / variant / "HotspotScanner.java").touch()
        self.commands = []
        self.manifests = []

    def record(self, program, *args):
        name = Path(program).name
        self.commands.append((name, args))
        if name == "aapt2" and args[0] == "link":
            self.manifests.append(ET.parse(args[args.index("--manifest")+1]).getroot())
        if name == "d8":
            # Satisfy the single-DEX inventory check with an empty placeholder.
            (args[args.index("--output")+1] / "classes.dex").touch()

    def invoke(self, *flags):
        self.commands.clear()
        self.manifests.clear()
        argv = [str(SOURCE), "--output", str(self.work), "--check-only", *flags]
        with chdir(self.work), patch.object(sys, "argv", argv), patch.dict(os.environ), patch.object(os, "umask"):
            builder.main()

    def check_manifests(self, app, tests, hotspot, voice, camera):
        package = JAVA + (".hotspot" if hotspot else "") + (".voice" if voice else "")
        self.assertEqual(app.get("package"), package)
        self.assertEqual(tests.get("package"), package + ".tests")
        for root in (app, tests):
            sdk = root.find("uses-sdk")
            self.assertEqual(sdk.get(ANDROID+"minSdkVersion"), "33" if hotspot else "26")
            self.assertEqual(sdk.get(ANDROID+"targetSdkVersion"), "36")
        runners = tests.findall("instrumentation")
        self.assertCountEqual([r.get(ANDROID+"name") for r in runners], [JAVA+".Smoke", JAVA+".UiSmoke"])
        self.assertEqual({r.get(ANDROID+"targetPackage") for r in runners}, {package})
        self.assertFalse(tests.findall("uses-permission"))
        expected = ["INTERNET", "ACCESS_NETWORK_STATE"]
        features = []
        if hotspot:
            expected += ["CHANGE_WIFI_STATE", "NEARBY_WIFI_DEVICES"]
            features.append("wifi")
        if voice:
            expected.append("RECORD_AUDIO")
            features.append("microphone")
        if camera:
            expected.append("CAMERA")
            features += ["camera", "camera.any", "camera.autofocus"]
        permissions = app.findall("uses-permission")
        self.assertCountEqual([p.get(ANDROID+"name") for p in permissions],
                              ["android.permission."+name for name in expected])
        for node in permissions:
            nearby = node.get(ANDROID+"name") == "android.permission.NEARBY_WIFI_DEVICES"
            self.assertEqual(node.get(ANDROID+"usesPermissionFlags"), "neverForLocation" if nearby else None)
        self.assertCountEqual([(f.get(ANDROID+"name"), f.get(ANDROID+"required")) for f in app.findall("uses-feature")],
                              [("android.hardware."+feature, "false") for feature in features])
        label = "Manjaro Mobile Chat" + (" Hotspot" if hotspot else "") + (" Voice" if voice else "")
        application = app.find("application")
        self.assertEqual(application.get(ANDROID+"label"), label if hotspot or voice else "@string/app_name")
        prefix = JAVA if hotspot or voice else ""
        activities = [(prefix+".MainActivity", "true")]
        if camera:
            activities.append((prefix+".ScanActivity", "false"))
        self.assertCountEqual([(a.get(ANDROID+"name"), a.get(ANDROID+"exported"))
                               for a in application.findall("activity")], activities)

    def test_all_feature_combinations(self):
        for hotspot, voice, qr in product((False, True), (False, True), ("off", "image", "camera")):
            with self.subTest(hotspot=hotspot, voice=voice, qr=qr):
                flags = ["--hotspot"] if hotspot else []
                if voice:
                    flags.append("--voice")
                if qr != "off":
                    flags.extend(["--zxing-core", str(self.core)])
                if qr == "camera":
                    flags.append("--qr-camera")
                self.invoke(*flags)
                self.check_manifests(*self.manifests, hotspot, voice, qr == "camera")
                api = "33" if hotspot else "26"
                self.assertEqual([args[args.index("--min-api")+1] for name, args in self.commands if name == "d8"],
                                 [api, api])
                self.assertEqual([name for name, _ in self.commands if name.endswith("-clang")],
                                 [f"aarch64-linux-android{api}-clang"]*2)
                app, tests = [a for n, a in self.commands if n == "aapt2" and a[0] == "link"]
                self.assertNotIn("--custom-package", tests)
                self.assertEqual("--custom-package" in app, hotspot or voice)
                if hotspot or voice:
                    self.assertEqual(app[app.index("--custom-package")+1], JAVA)
                selected, = [a for n, a in self.commands if n == "javac" and Path("app-classes") in a]
                self.assertIn(Path("generated") / builder.PACKAGE / "R.java", selected)
                self.assertIn(builder.SOURCE / "MainActivity.java", selected)
                self.assertEqual(builder.SOURCE / "HotspotFeature.java" in selected, not hotspot)
                self.assertEqual(builder.HOTSPOT / "HotspotFeature.java" in selected, hotspot)
                self.assertEqual(builder.HOTSPOT / "Sharing.java" in selected, hotspot)
                wifi_code = builder.HOTSPOT / ("off" if qr == "off" else "qr") / "WifiCode.java"
                self.assertEqual([p for p in selected if isinstance(p, Path) and p.name == "WifiCode.java"],
                                 [wifi_code] if hotspot else [])
                scanner = builder.HOTSPOT / ("scan" if qr == "camera" else "off") / "HotspotScanner.java"
                self.assertEqual([p for p in selected if isinstance(p, Path) and p.name == "HotspotScanner.java"],
                                 [scanner] if hotspot else [])
                self.assertFalse(any(str(p).endswith("Unrelated.java") for p in selected))
                self.assertEqual(builder.SOURCE / "VoiceFeature.java" in selected, not voice)
                self.assertEqual(builder.VOICE / "VoiceFeature.java" in selected, voice)
                self.assertEqual(builder.QR / "off/QrFeature.java" in selected, qr == "off")
                self.assertEqual(builder.QR / "ScanOption.java" in selected, qr == "image")
                self.assertEqual(builder.CAMERA / "ScanActivity.java" in selected, qr == "camera")

    def test_external_manifest_helpers_preserve_class_names_and_signatures(self):
        path = self.work / "AndroidManifest.xml"
        tests = self.work / "tests.xml"
        self.assertEqual(builder.camera_manifest(path), path)
        self.check_manifests(ET.parse(path).getroot(), ET.parse(builder.TESTS / "AndroidManifest.xml").getroot(),
                             False, False, True)
        self.assertEqual(builder.voice_manifest(path, camera=True), path)
        self.assertEqual(builder.voice_test_manifest(tests), tests)
        self.check_manifests(ET.parse(path).getroot(), ET.parse(tests).getroot(), False, True, True)
        for voice in (True, False):
            self.assertEqual(builder.hotspot_manifest(path, camera=False, voice=voice), path)
            self.assertEqual(builder.hotspot_test_manifest(tests, voice=voice), tests)
            self.check_manifests(ET.parse(path).getroot(), ET.parse(tests).getroot(), True, voice, False)

    def test_hotspot_cannot_bypass_qr_requirements_or_use_missing_sources(self):
        with self.assertRaises(SystemExit):
            self.invoke("--hotspot", "--qr-camera")
        self.core.write_bytes(b"tampered fixture!")
        with self.assertRaisesRegex(SystemExit, "pinned"):
            self.invoke("--hotspot", "--zxing-core", str(self.core))
        self.assertFalse(self.commands)
        (builder.HOTSPOT / "HotspotFeature.java").unlink()
        with self.assertRaisesRegex(SystemExit, "hotspot feature"):
            self.invoke("--hotspot")
        self.assertFalse(self.manifests)

    def test_missing_wifi_code_does_not_fall_back_to_another_branch(self):
        (builder.HOTSPOT / "qr/WifiCode.java").unlink()
        with self.assertRaisesRegex(SystemExit, "hotspot feature"):
            self.invoke("--hotspot", "--zxing-core", str(self.core))
        self.assertFalse(self.manifests)
        self.invoke("--hotspot")
        (builder.HOTSPOT / "off/WifiCode.java").unlink()
        with self.assertRaisesRegex(SystemExit, "hotspot feature"):
            self.invoke("--hotspot")
        self.invoke("--zxing-core", str(self.core))
