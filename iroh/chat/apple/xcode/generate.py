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

APPLE = Path(__file__).resolve().parents[1]
SWIFT = ("App.swift", "Bridge.swift", "Controller.swift", "Conversation.swift",
         "InviteQR.swift", "Mark.swift", "Pairing.swift", "State.swift")
ICONS = ("AppIcon60@2x.png", "AppIcon60@3x.png", "AppIcon76@2x.png", "AppIcon83@2x.png")
NAME = "ManjaroMobileChat"


def project():
    """A single SwiftUI app target, no package manager or build script phases."""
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
                    flags["SWIFT_ACTIVE_COMPILATION_CONDITIONS"] = "DEBUG $(inherited)"
                else:
                    flags["GCC_GENERATE_DEBUGGING_SYMBOLS"] = "NO"
                    flags["SWIFT_SERIALIZE_DEBUGGING_OPTIONS"] = "NO"
            configs.append(add("XCBuildConfiguration", name=name, buildSettings=flags))
        return add("XCConfigurationList", buildConfigurations=configs,
                   defaultConfigurationIsVisible="0", defaultConfigurationName="Release")

    sources, compile_files = phase(SWIFT, "sourcecode.swift", "PBXSourcesBuildPhase")
    icons, resources = phase(ICONS, "image.png", "PBXResourcesBuildPhase")
    _, frameworks = phase((), "", "PBXFrameworksBuildPhase")
    sources.append(add("PBXFileReference", path="mm_chat.h", lastKnownFileType="sourcecode.c.h",
                       sourceTree="<group>"))
    info = add("PBXFileReference", path="Info.plist", lastKnownFileType="text.plist.xml", sourceTree="<group>")
    product = add("PBXFileReference", path=NAME + ".app", explicitFileType="wrapper.application",
                  includeInIndex="0", sourceTree="BUILT_PRODUCTS_DIR")
    products = add("PBXGroup", name="Products", children=[product], sourceTree="<group>")
    source_group = add("PBXGroup", path="Sources", children=sources, sourceTree="<group>")
    icon_group = add("PBXGroup", path="Icons", children=icons, sourceTree="<group>")
    main = add("PBXGroup", children=[source_group, icon_group, info, products], sourceTree="<group>")
    project_configs = configurations({
        "SDKROOT": "iphoneos", "IPHONEOS_DEPLOYMENT_TARGET": "17.0",
        "ARCHS": "arm64", "CLANG_ENABLE_MODULES": "YES",
    })
    target_configs = configurations({
        "PRODUCT_NAME": NAME, "PRODUCT_BUNDLE_IDENTIFIER": "org.example.ManjaroMobileChat",
        "CODE_SIGN_STYLE": "Automatic", "SUPPORTED_PLATFORMS": "iphoneos iphonesimulator",
        "SUPPORTS_MACCATALYST": "NO", "TARGETED_DEVICE_FAMILY": "1,2",
        "INFOPLIST_FILE": "Info.plist", "SWIFT_VERSION": "6.0",
        "SWIFT_OBJC_BRIDGING_HEADER": "Sources/mm_chat.h",
        "LIBRARY_SEARCH_PATHS[sdk=iphoneos*]": ['"$(PROJECT_DIR)/Rust/ios"'],
        "LIBRARY_SEARCH_PATHS[sdk=iphonesimulator*]": ['"$(PROJECT_DIR)/Rust/sim"'],
        "OTHER_LDFLAGS": ["$(inherited)", "-lmm_chat", "-liconv", "-lresolv", "-lobjc",
                          "-framework", "Security", "-framework", "SystemConfiguration",
                          "-framework", "CoreFoundation", "-framework", "Foundation",
                          "-framework", "Network"],
    })
    target = add("PBXNativeTarget", name=NAME, productName=NAME, productReference=product,
                 productType="com.apple.product-type.application", buildConfigurationList=target_configs,
                 buildPhases=[compile_files, frameworks, resources], buildRules=[], dependencies=[])
    root = add("PBXProject", buildConfigurationList=project_configs, compatibilityVersion="Xcode 14.0",
               developmentRegion="en", hasScannedForEncodings="0", knownRegions=["en", "Base"],
               mainGroup=main, productRefGroup=products, projectDirPath="", projectRoot="", targets=[target])
    return {"archiveVersion": "1", "classes": {}, "objectVersion": "56", "objects": objects, "rootObject": root}


def info_plist():
    def icons(*names):
        return {"CFBundlePrimaryIcon": {"CFBundleIconFiles": list(names)}}

    return {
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


def generate(libs, destination):
    if destination.exists() or destination.is_symlink():
        raise ValueError("Choose a new directory to preserve existing Xcode edits.")
    archives = {sdk: libs / sdk / "libmm_chat.a" for sdk in ("ios", "sim")}
    for sdk, archive in archives.items():
        if not archive.is_file() or archive.stat().st_size == 0:
            raise ValueError(f"Missing {sdk}/libmm_chat.a")
    if filecmp.cmp(*archives.values(), shallow=False):
        raise ValueError("Expected distinct device and Simulator libraries.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        scratch = Path(scratch)
        root = scratch / NAME
        sources = root / "Sources"
        sources.mkdir(parents=True)
        for name in SWIFT:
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
        (bundle / "project.pbxproj").write_bytes(plistlib.dumps(project(), sort_keys=False))
        (root / "Info.plist").write_bytes(plistlib.dumps(info_plist()))
        root.rename(destination)


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("libs", type=Path, help="Folder containing ios/ and sim/ archives")
    parser.add_argument("destination", type=Path, help="New editable project directory")
    args = parser.parse_args()
    try:
        generate(args.libs.absolute(), args.destination.absolute())
    except ValueError as error:
        parser.error(str(error))
    print(f"Created {NAME}.xcodeproj in the requested directory.")
