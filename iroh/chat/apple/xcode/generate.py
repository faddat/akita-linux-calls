#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Create a self-contained Xcode snapshot. Does not run Xcode or sign anything."""
import argparse
import filecmp
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
from xml.etree import ElementTree as ET

APPLE = Path(__file__).resolve().parents[1]
SWIFT = ("App.swift", "Bridge.swift", "Controller.swift", "Conversation.swift",
         "InviteQR.swift", "InviteScanner.swift", "Mark.swift", "Pairing.swift", "State.swift")
VOICE = ("Voice.swift", "VoiceAudio.swift", "VoiceControls.swift")
ICONS = ("AppIcon60@2x.png", "AppIcon60@3x.png", "AppIcon76@2x.png", "AppIcon83@2x.png")
NAME = "ManjaroMobileChat"
SMOKE = "OfflineSmoke"


def project(ui_smoke=False, voice=False):
    """One SwiftUI app, with a separate simulator UI test target on request."""
    objects = {}

    def add(kind, **fields):
        key = f"{len(objects) + 1:024X}"
        objects[key] = {"isa": kind, **fields}
        return key

    def phase(names, file_type, kind):
        refs, files = [], []
        for name in names:
            ref = add("PBXFileReference", path=name, lastKnownFileType=file_type, sourceTree="<group>")
            refs.append(ref)
            files.append(add("PBXBuildFile", fileRef=ref))
        return refs, add(kind, files=files, buildActionMask="2147483647", runOnlyForDeploymentPostprocessing="0")

    def configurations(settings):
        configs = []
        for name, optimization in [("Debug", "-Onone"), ("Release", "-O")]:
            flags = dict(settings)
            if "SWIFT_VERSION" in flags:
                flags["SWIFT_OPTIMIZATION_LEVEL"] = optimization
                if name == "Debug":
                    key = "SWIFT_ACTIVE_COMPILATION_CONDITIONS"
                    flags[key] = "DEBUG " + flags.get(key, "$(inherited)")
                else:
                    flags["GCC_GENERATE_DEBUGGING_SYMBOLS"] = "NO"
                    flags["SWIFT_SERIALIZE_DEBUGGING_OPTIONS"] = "NO"
            configs.append(add("XCBuildConfiguration", name=name, buildSettings=flags))
        return add("XCConfigurationList", buildConfigurations=configs,
                   defaultConfigurationIsVisible="0", defaultConfigurationName="Release")

    sources, compile_files = phase(SWIFT + (VOICE if voice else ()), "sourcecode.swift", "PBXSourcesBuildPhase")
    icons, resources = phase(ICONS, "image.png", "PBXResourcesBuildPhase")
    _, frameworks = phase((), "", "PBXFrameworksBuildPhase")
    sources.append(add("PBXFileReference", path="mm_chat.h", lastKnownFileType="sourcecode.c.h",
                       sourceTree="<group>"))
    info = add("PBXFileReference", path="Info.plist", lastKnownFileType="text.plist.xml", sourceTree="<group>")
    sim_info = add("PBXFileReference", path="Info-Simulator.plist", lastKnownFileType="text.plist.xml",
                   sourceTree="<group>")
    product_name = "ManjaroVoiceLab" if voice else NAME
    product = add("PBXFileReference", path=product_name + ".app", explicitFileType="wrapper.application",
                  includeInIndex="0", sourceTree="BUILT_PRODUCTS_DIR")
    products = add("PBXGroup", name="Products", children=[product], sourceTree="<group>")
    source_group = add("PBXGroup", path="Sources", children=sources, sourceTree="<group>")
    icon_group = add("PBXGroup", path="Icons", children=icons, sourceTree="<group>")
    main = add("PBXGroup", children=[source_group, icon_group, info, sim_info, products], sourceTree="<group>")
    project_configs = configurations({
        "SDKROOT": "iphoneos", "IPHONEOS_DEPLOYMENT_TARGET": "17.0",
        "ARCHS": "arm64", "CLANG_ENABLE_MODULES": "YES",
    })
    app_settings = {
        "PRODUCT_NAME": product_name, "PRODUCT_BUNDLE_IDENTIFIER": "org.example.ManjaroMobileChat",
        "CODE_SIGN_STYLE": "Automatic", "SUPPORTED_PLATFORMS": "iphoneos iphonesimulator",
        "SUPPORTS_MACCATALYST": "NO", "TARGETED_DEVICE_FAMILY": "1,2",
        "INFOPLIST_FILE": "Info.plist", "SWIFT_VERSION": "6.0",
        "INFOPLIST_FILE[sdk=iphonesimulator*]": "Info-Simulator.plist",
        "SWIFT_OBJC_BRIDGING_HEADER": "Sources/mm_chat.h",
        "LIBRARY_SEARCH_PATHS[sdk=iphoneos*]": ['"$(PROJECT_DIR)/Rust/ios"'],
        "LIBRARY_SEARCH_PATHS[sdk=iphonesimulator*]": ['"$(PROJECT_DIR)/Rust/sim"'],
        "OTHER_LDFLAGS": ["$(inherited)", "-lmm_chat", "-liconv", "-lresolv", "-lobjc",
                          "-framework", "Security", "-framework", "SystemConfiguration",
                          "-framework", "CoreFoundation", "-framework", "Foundation",
                          "-framework", "Network"],
    }
    if voice:
        app_settings.update({
            "PRODUCT_BUNDLE_IDENTIFIER": "org.example.ManjaroMobileChat.Voice",
            "SWIFT_ACTIVE_COMPILATION_CONDITIONS": "MM_VOICE $(inherited)",
            "OTHER_SWIFT_FLAGS": ["$(inherited)", "-Xcc", "-DMM_VOICE"],
        })
    target_configs = configurations(app_settings)
    target = add("PBXNativeTarget", name=NAME, productName=product_name, productReference=product,
                 productType="com.apple.product-type.application", buildConfigurationList=target_configs,
                 buildPhases=[compile_files, frameworks, resources], buildRules=[], dependencies=[])
    root = add("PBXProject", buildConfigurationList=project_configs, compatibilityVersion="Xcode 14.0",
               developmentRegion="en", hasScannedForEncodings="0", knownRegions=["en", "Base"],
               mainGroup=main, productRefGroup=products, projectDirPath="", projectRoot="", targets=[target])
    if ui_smoke:
        refs, compile_test = phase([SMOKE + ".swift"], "sourcecode.swift", "PBXSourcesBuildPhase")
        refs.append(add("PBXFileReference", path="Info.plist", lastKnownFileType="text.plist.xml",
                        sourceTree="<group>"))
        group = add("PBXGroup", path="UITests", children=refs, sourceTree="<group>")
        objects[main]["children"].append(group)
        test_product = add("PBXFileReference", path=SMOKE + ".xctest", explicitFileType="wrapper.cfbundle",
                           includeInIndex="0", sourceTree="BUILT_PRODUCTS_DIR")
        objects[products]["children"].append(test_product)
        settings = configurations({
            "PRODUCT_NAME": SMOKE, "PRODUCT_BUNDLE_IDENTIFIER": "org.example.ManjaroMobileChat.OfflineSmoke",
            "SDKROOT": "iphonesimulator", "SUPPORTED_PLATFORMS": "iphonesimulator",
            "SUPPORTS_MACCATALYST": "NO", "TARGETED_DEVICE_FAMILY": "1", "SWIFT_VERSION": "6.0",
            "GENERATE_INFOPLIST_FILE": "YES", "INFOPLIST_FILE": "UITests/Info.plist",
            "TEST_TARGET_NAME": NAME,
        })
        proxy = add("PBXContainerItemProxy", containerPortal=root, proxyType="1",
                    remoteGlobalIDString=target, remoteInfo=NAME)
        dependency = add("PBXTargetDependency", target=target, targetProxy=proxy)
        _, test_frameworks = phase((), "", "PBXFrameworksBuildPhase")
        test = add("PBXNativeTarget", name=SMOKE, productName=SMOKE, productReference=test_product,
                   productType="com.apple.product-type.bundle.ui-testing", buildConfigurationList=settings,
                   buildPhases=[compile_test, test_frameworks], buildRules=[], dependencies=[dependency])
        objects[root]["targets"].append(test)
        objects[root]["attributes"] = {"TargetAttributes": {test: {"TestTargetID": target}}}
    return {"archiveVersion": "1", "classes": {}, "objectVersion": "56", "objects": objects, "rootObject": root}


def smoke_scheme(graph):
    """Explicit test-only scheme, without changing the app's own scheme."""
    scheme = ET.Element("Scheme", version="1.7")
    build = ET.SubElement(scheme, "BuildAction", parallelizeBuildables="YES", buildImplicitDependencies="YES")
    entries = ET.SubElement(build, "BuildActionEntries")
    action = ET.SubElement(scheme, "TestAction", buildConfiguration="Debug", shouldUseLaunchSchemeArgsEnv="NO")
    tests = ET.SubElement(action, "Testables")
    objects = graph["objects"]
    for key in objects[graph["rootObject"]]["targets"]:
        target = objects[key]
        attrs = dict(BuildableIdentifier="primary", BlueprintIdentifier=key, BlueprintName=target["name"],
                     BuildableName=objects[target["productReference"]]["path"],
                     ReferencedContainer="container:" + NAME + ".xcodeproj")
        entry = ET.SubElement(entries, "BuildActionEntry", buildForTesting="YES", buildForRunning="NO",
                              buildForProfiling="NO", buildForArchiving="NO", buildForAnalyzing="NO")
        ET.SubElement(entry, "BuildableReference", **attrs)
        if target["name"] == SMOKE:
            test = ET.SubElement(tests, "TestableReference", skipped="NO", parallelizable="NO")
            ET.SubElement(test, "BuildableReference", **attrs)
    ET.indent(scheme)
    return ET.tostring(scheme, encoding="utf-8", xml_declaration=True)


def info_plist(simulator=False, voice=False):
    def icons(*names):
        return {"CFBundlePrimaryIcon": {"CFBundleIconFiles": list(names)}}

    info = {
        "CFBundleDevelopmentRegion": "en", "CFBundleDisplayName": "Manjaro Mobile Chat",
        "CFBundleExecutable": "$(EXECUTABLE_NAME)", "CFBundleIdentifier": "$(PRODUCT_BUNDLE_IDENTIFIER)",
        "CFBundleName": "$(PRODUCT_NAME)", "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "0.1", "CFBundleVersion": "1",
        "CFBundleIcons": icons("AppIcon60"), "CFBundleIcons~ipad": icons("AppIcon76", "AppIcon83"),
        "NSLocalNetworkUsageDescription": "Connect directly to a person you invite on your local network while Chat is open.",
        "LSRequiresIPhoneOS": True, "UILaunchScreen": {},
        "UIApplicationSceneManifest": {"UIApplicationSupportsMultipleScenes": False},
        "UISupportedInterfaceOrientations~ipad": [
            "UIInterfaceOrientationPortrait", "UIInterfaceOrientationPortraitUpsideDown",
            "UIInterfaceOrientationLandscapeLeft", "UIInterfaceOrientationLandscapeRight"],
        "UISupportedInterfaceOrientations": ["UIInterfaceOrientationPortrait",
                                              "UIInterfaceOrientationLandscapeLeft",
                                              "UIInterfaceOrientationLandscapeRight"],
    }
    if voice:
        info["CFBundleDisplayName"] = "Manjaro Voice Lab"
        info["NSMicrophoneUsageDescription"] = (
            "Send your voice during a call you place or answer. Audio travels "
            "directly to your chat partner or through an Internet relay."
        )
    if not simulator:
        info["NSCameraUsageDescription"] = (
            "Scan another person’s chat invitation QR code. Chat does not save camera images."
        )
    return info


def generate(libs, destination, ui_smoke=False, voice=False):
    if destination.exists() or destination.is_symlink():
        raise ValueError("Choose a new directory to preserve existing Xcode edits.")
    archives = {sdk: libs / sdk / "libmm_chat.a" for sdk in ("ios", "sim")}
    for sdk, archive in archives.items():
        if not archive.is_file() or archive.stat().st_size == 0:
            raise ValueError(f"Missing {sdk}/libmm_chat.a")
        if voice:
            symbols = subprocess.run(["xcrun", "nm", "--no-llvm-bc", "-gU", archive], stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL)
            if symbols.returncode or b"_mm_voice_version" not in symbols.stdout.split():
                raise ValueError(f"Missing mm_voice_version in {sdk} archive. Rebuild with --voice.")
    if filecmp.cmp(*archives.values(), shallow=False):
        raise ValueError("Expected distinct device and Simulator libraries.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        scratch = Path(scratch)
        root = scratch / NAME
        sources = root / "Sources"
        sources.mkdir(parents=True)
        for name in SWIFT + (VOICE if voice else ()):
            shutil.copyfile(APPLE / name, sources / name)
        shutil.copyfile(APPLE.parent / "mm_chat.h", sources / "mm_chat.h")
        for sdk, archive in archives.items():
            folder = root / "Rust" / sdk
            folder.mkdir(parents=True)
            shutil.copyfile(archive, folder / archive.name)

        icons = root / "Icons"
        icons.mkdir()
        env = dict(os.environ, TMPDIR=str(scratch))
        executable = scratch / "icons"
        subprocess.run(["xcrun", "--sdk", "macosx", "swiftc", "-module-cache-path", scratch / "cache",
                        "-parse-as-library", sources / "Mark.swift", APPLE / "tools/Icon.swift",
                        "-o", executable], check=True, env=env)
        subprocess.run([executable, "ios", icons], check=True, env=env)
        if not all((icons / name).is_file() for name in ICONS):
            raise ValueError("Icon rendering did not produce the expected images.")

        bundle = root / (NAME + ".xcodeproj")
        bundle.mkdir()
        graph = project(ui_smoke, voice=voice)
        (bundle / "project.pbxproj").write_bytes(plistlib.dumps(graph, sort_keys=False))
        (root / "Info.plist").write_bytes(plistlib.dumps(info_plist(voice=voice)))
        (root / "Info-Simulator.plist").write_bytes(plistlib.dumps(info_plist(simulator=True, voice=voice)))
        if ui_smoke:
            tests = root / "UITests"
            tests.mkdir()
            shutil.copyfile(APPLE / "xcode" / (SMOKE + ".swift"), tests / (SMOKE + ".swift"))
            (tests / "Info.plist").write_bytes(plistlib.dumps({"MMExpectedSimulator": "$(MM_SMOKE_UDID)"}))
            schemes = bundle / "xcshareddata/xcschemes"
            schemes.mkdir(parents=True)
            (schemes / (SMOKE + ".xcscheme")).write_bytes(smoke_scheme(graph))
        root.rename(destination)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ui-smoke", action="store_true", help="Include the iOS Simulator offline UI test")
    parser.add_argument("--voice", action="store_true", help="Build the separate foreground Voice Lab app")
    parser.add_argument("libs", type=Path, help="Folder containing ios/ and sim/ archives")
    parser.add_argument("destination", type=Path, help="New editable project directory")
    args = parser.parse_args()
    try:
        generate(args.libs.absolute(), args.destination.absolute(), ui_smoke=args.ui_smoke, voice=args.voice)
    except ValueError as error:
        parser.error(str(error))
    print(f"Created {NAME}.xcodeproj in the requested directory.")
