# SPDX-License-Identifier: GPL-2.0-only
"""Validate the generated source and privacy split without running Xcode."""
from pathlib import Path
import plistlib
import runpy


def check():
    root = Path(__file__).resolve().parents[1]
    make = runpy.run_path(str(root / "xcode/generate.py"))
    voice_files = {"Voice.swift", "VoiceAudio.swift", "VoiceControls.swift"}
    text_files = {path.name for path in root.glob("*.swift")} - voice_files
    for voice in (False, True):
        product = "ManjaroVoiceLab" if voice else "ManjaroMobileChat"
        identifier = "org.example.ManjaroMobileChat" + (".Voice" if voice else "")
        for simulator in (False, True):
            info = make["info_plist"](simulator=simulator, voice=voice)
            assert ("NSMicrophoneUsageDescription" in info) == voice
            if voice:
                notice = info["NSMicrophoneUsageDescription"]
                assert "directly" in notice and "Internet relay" in notice
            assert ("NSCameraUsageDescription" in info) != simulator
            assert not any(key.startswith("NSPhotoLibrary") for key in info)
            assert info["CFBundleDisplayName"] == ("Manjaro Voice Lab" if voice else "Manjaro Mobile Chat")

        for smoke in (False, True):
            graph = make["project"](ui_smoke=smoke, voice=voice)
            objects = plistlib.loads(plistlib.dumps(graph))["objects"]
            targets = objects[graph["rootObject"]]["targets"]
            assert len(targets) == 1 + int(smoke)
            app = objects[targets[0]]
            source_phase = objects[app["buildPhases"][0]]
            files = {objects[objects[ref]["fileRef"]]["path"] for ref in source_phase["files"]}
            assert files == (text_files | voice_files if voice else text_files)
            assert objects[app["productReference"]]["path"] == product + ".app"
            for ref in objects[app["buildConfigurationList"]]["buildConfigurations"]:
                config = objects[ref]
                settings = config["buildSettings"]
                flags = settings.get("SWIFT_ACTIVE_COMPILATION_CONDITIONS", "").split()
                assert ("DEBUG" in flags) == (config["name"] == "Debug")
                assert ("MM_VOICE" in flags) == voice
                assert ("-DMM_VOICE" in settings.get("OTHER_SWIFT_FLAGS", [])) == voice
                assert settings["PRODUCT_NAME"] == product
                assert settings["PRODUCT_BUNDLE_IDENTIFIER"] == identifier
            if smoke:
                assert (product + ".app").encode() in make["smoke_scheme"](graph)


if __name__ == "__main__":
    check()
    print("Text and voice Xcode source, identity and permission checks passed.")
