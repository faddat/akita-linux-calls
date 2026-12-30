#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build ARM64 mm-chat release artifacts on Apple Silicon. Offline by default."""

import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib

HERE = Path(__file__).resolve().parent
CORE = HERE.parent / "core"
TOOLS = HERE.parents[1] / "build"
HOST = "aarch64-apple-darwin"
TARGETS = {
    "mac": HOST,
    "ios": "aarch64-apple-ios",
    "sim": "aarch64-apple-ios-sim",
    "android": "aarch64-linux-android",
    "linux": "aarch64-unknown-linux-musl",
}
APPLE = {
    "mac": ("macosx", "arm64-apple-macos11.0"),
    "ios": ("iphoneos", "arm64-apple-ios16.0"),
    "sim": ("iphonesimulator", "arm64-apple-ios16.0-simulator"),
}
NDK_VERSION = "28.2.13676358"
VERSION = "1.98.1"
STD = f"rust-std-{VERSION}-{TARGETS['linux']}"
ZIG = "zig-aarch64-macos-0.15.2"
ARCHIVES = {
    STD: "7e0ad2e67817f224b7a6331e48d6397303fc050edaccf81784ed786ffddc884a",
    ZIG: "3cc2bab367e185cdfb27501c4b30b1b0653c28d9f73df8dc91488e66ece5fa6b",
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def artifacts(name):
    if name == "linux":
        return ("mm-chat",)
    if name == "mac":
        return ("libmm_chat.a", "mm-chat")
    return ("libmm_chat.a",)


def environment(work):
    # Keep the compiler search path. Avoid global Cargo config, wrappers and flags.
    env = {
        k: os.environ[k]
        for k in (
            "HOME",
            "PATH",
            "DEVELOPER_DIR",
            "RUSTUP_HOME",
            "RUSTUP_TOOLCHAIN",
            "LANG",
        )
        if k in os.environ
    }
    (work / "tmp").mkdir(exist_ok=True)
    env.update(
        CARGO_HOME=str(work / "cargo"),
        CARGO_NET_OFFLINE="true",
        CARGO_TARGET_DIR=str(work / "target"),
        RUSTUP_AUTO_INSTALL="0",
        CARGO_PROFILE_RELEASE_STRIP="debuginfo",
        TMPDIR=str(work / "tmp"),
        IPHONEOS_DEPLOYMENT_TARGET="16.0",
        CLANG_MODULE_CACHE_PATH=str(work / "clang-cache"),
    )
    return env


def snapshot(work):
    project = work / "core"
    project.mkdir()
    for name in ("Cargo.toml", "Cargo.lock"):
        shutil.copyfile(CORE / name, project / name)
    for path in (CORE / "src").rglob("*.rs"):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Expected regular Rust sources")
        dst = project / path.relative_to(CORE)
        dst.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(path, dst)
    return project


def prepare_mac(work):
    # Reuse the helper's pinned netwatch archive verification, monitor, and lock edit.
    spec = importlib.util.spec_from_file_location(
        "iroh_polling", TOOLS / "build-mac.py"
    )
    helper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(helper)
    project = work / "core"
    lock = helper.local_lock((project / "Cargo.lock").read_text())
    archives = list(
        (work / "cargo/registry/cache").glob(f"index.crates.io-*/{helper.CRATE}.crate")
    )
    if len(archives) != 1:
        raise ValueError(f"Expected one cached {helper.CRATE} archive")
    helper.polling_source(archives[0], work)
    mac = work / "mac-core"
    mac.mkdir()
    shutil.copytree(project / "src", mac / "src")
    (mac / "Cargo.lock").write_text(lock)
    (mac / "Cargo.toml").write_text((project / "Cargo.toml").read_text() + helper.PATCH)
    return mac


def seed_cache(work, homes):
    """Copy only public crates.io index data and verified, locked archives."""
    packages = tomllib.loads((work / "core/Cargo.lock").read_text())["package"]
    registry = work / "cargo/registry"
    for home in homes:
        for index in (home / "registry/index").glob("index.crates.io-*"):
            dest = registry / "index" / index.name
            if not dest.exists():
                shutil.copytree(index, dest)
            cache = registry / "cache" / index.name
            cache.mkdir(parents=True, exist_ok=True)
            for pkg in packages:
                if "checksum" not in pkg:
                    continue
                name = f"{pkg['name']}-{pkg['version']}.crate"
                src = home / "registry/cache" / index.name / name
                if not (cache / name).exists() and src.is_file():
                    if digest(src) != pkg["checksum"]:
                        raise ValueError(f"Unexpected checksum for {name}")
                    shutil.copyfile(src, cache / name)


def linux_tools(work, cache):
    """Extract the same two pinned archives as iroh/build/build.sh."""
    if not cache:
        raise ValueError("Linux requires --linux-cache from iroh/build/build.sh")
    for name, expected in ARCHIVES.items():
        archive = cache / (name + ".tar.xz")
        if digest(archive) != expected:
            raise ValueError(f"Unexpected checksum for {archive.name}")
        dst = work / name
        dst.mkdir()
        cmd = ["tar", "xf", str(archive), "-C", str(dst)]
        if name == STD:
            cmd += ["--strip-components=2", f"{STD}/rust-std-{TARGETS['linux']}/lib"]
        else:
            cmd += ["--strip-components=1"]
        subprocess.run(cmd, check=True)


def android_tools(ndk):
    if not ndk:
        raise ValueError("Android requires --ndk or ANDROID_NDK_HOME")
    if (
        f"Pkg.Revision = {NDK_VERSION}"
        not in (ndk / "source.properties").read_text().splitlines()
    ):
        raise ValueError(f"Expected Android NDK {NDK_VERSION}")
    toolchain = ndk / "toolchains/llvm/prebuilt/darwin-x86_64/bin"
    cc, ar = toolchain / "aarch64-linux-android26-clang", toolchain / "llvm-ar"
    if not all(os.access(path, os.X_OK) for path in (cc, ar)):
        raise ValueError("Missing NDK compiler or archiver")
    return str(cc), str(ar)


def target_env(name, work, env, ndk):
    env = env.copy()
    root = subprocess.check_output(
        ["rustc", "--print", "sysroot"], cwd=work, env=env, text=True
    ).strip()
    if name == "mac":
        env["MACOSX_DEPLOYMENT_TARGET"] = "11.0"
    if name == "android":
        cc, ar = android_tools(ndk)
        env.update(
            CC_aarch64_linux_android=cc,
            AR_aarch64_linux_android=ar,
            CARGO_TARGET_AARCH64_LINUX_ANDROID_LINKER=cc,
        )
    if name == "linux":
        linker = Path(root) / "lib/rustlib" / HOST / "bin/rust-lld"
        if not os.access(linker, os.X_OK):
            raise ValueError("Missing rust-lld for the selected toolchain")
        env.update(
            ZIG_GLOBAL_CACHE_DIR=str(work / "global-cache"),
            ZIG_LOCAL_CACHE_DIR=str(work / "local-cache"),
            AKITA_ZIG=str(work / ZIG / "zig"),
            CC_aarch64_unknown_linux_musl=str(TOOLS / "zig-cc.sh"),
            AR_aarch64_unknown_linux_musl=str(TOOLS / "zig-ar.sh"),
            CARGO_TARGET_AARCH64_UNKNOWN_LINUX_MUSL_LINKER=str(linker),
            CARGO_PROFILE_RELEASE_STRIP="symbols",
            CARGO_PROFILE_RELEASE_OPT_LEVEL="2",
            CARGO_ENCODED_RUSTFLAGS="\x1f".join(
                (
                    f"--sysroot={work / STD}",
                    "-Clink-self-contained=yes",
                    "-Ctarget-feature=+crt-static",
                )
            ),
        )
    # Remap both Rust panic locations (including std) and native __FILE__.
    maps = [(Path.home(), "/builder"), (Path(root), "/rust"), (work, "/build")]
    if name == "android":
        maps.append((ndk, "/ndk"))
    remap(env, TARGETS[name], maps)
    return env


def remap(env, target, maps):
    paths = [f"{source}={replacement}" for source, replacement in maps]
    flags = ["--remap-path-scope=all", *("--remap-path-prefix=" + p for p in paths)]
    if env.get("CARGO_ENCODED_RUSTFLAGS"):
        flags.insert(0, env["CARGO_ENCODED_RUSTFLAGS"])
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(flags)
    env["CC_SHELL_ESCAPED_FLAGS"] = "1"
    flags = shlex.join(["-ffile-prefix-map=" + p for p in paths])
    for key in ("CFLAGS", "CXXFLAGS"):
        env[key + "_" + target.replace("-", "_")] = flags


def validate_paths(path, work):
    data = path.read_bytes()
    patterns = [
        b"/Users/",
        b"/private/var/folders/",
        os.fsencode(work),
        os.fsencode(Path.home()) + b"/",
    ]
    if any(marker in data for marker in patterns):
        raise ValueError("Build path found in " + path.name)


def clean_release(name, work, release, env):
    clean = Path(tempfile.mkdtemp(dir=work, prefix=f"checked-{name}-"))
    if name != "linux":
        # The precompiled compiler-builtins archive can carry producer paths in DWARF.
        strip = shutil.which("llvm-strip", path=env["PATH"])
        if name == "android":
            strip = Path(env["AR_aarch64_linux_android"]).with_name("llvm-strip")
        if not strip:
            raise ValueError("Install LLVM's llvm-strip for static archive cleanup")
        subprocess.run(
            [
                strip,
                "--strip-debug",
                "-o",
                clean / "libmm_chat.a",
                release / "libmm_chat.a",
            ],
            cwd=work,
            env=env,
            check=True,
        )
    if name in ("linux", "mac"):
        shutil.copy2(release / "mm-chat", clean / "mm-chat")
    for filename in artifacts(name):
        validate_paths(clean / filename, work)
    return clean


def cargo_args(name, voice=False):
    args = [
        "cargo",
        "build",
        "--locked",
        "--offline",
        "--release",
        "--jobs",
        "3",
        "--target",
        TARGETS[name],
    ]
    if voice:
        args.extend(["--features", "voice"])
    if name != "linux":
        args.append("--lib")
    if name in ("mac", "linux"):
        args += ["--bin", "mm-chat"]
    return args


def link_check(name, archive, work, env, voice=False):
    inputs = ["-I", str(HERE.parent), str(HERE / "link.c"), str(archive)]
    if voice:
        inputs.insert(0, "-DMM_VOICE")
    if name in APPLE:
        sdk, triple = APPLE[name]
        cmd = [
            "xcrun",
            "--sdk",
            sdk,
            "clang",
            "-target",
            triple,
            *inputs,
            "-framework",
            "CoreFoundation",
            "-framework",
            "Security",
            "-framework",
            "SystemConfiguration",
            "-framework",
            "Foundation",
            "-liconv",
            "-lresolv",
            "-lobjc",
            *([] if name == "mac" else ["-framework", "Network"]),
        ]
    else:
        cmd = [
            env["CC_aarch64_linux_android"],
            "-shared",
            "-Wl,--no-undefined,-z,max-page-size=16384",
            *inputs,
            "-llog",
            "-landroid",
            "-ldl",
            "-lm",
        ]
    subprocess.run(
        [*cmd, "-o", str(work / ("check-" + name))], cwd=work, env=env, check=True
    )


def compile_one(name, work, env, ndk, voice=False):
    project = work / ("mac-core" if name == "mac" else "core")
    env = target_env(name, work, env, ndk)
    subprocess.run(cargo_args(name, voice), cwd=project, env=env, check=True)
    release = Path(env["CARGO_TARGET_DIR"]) / TARGETS[name] / "release"
    release = clean_release(name, work, release, env)
    if name != "linux":
        link_check(name, release / "libmm_chat.a", work, env, voice)
    if name in ("linux", "mac"):
        kind = subprocess.check_output(["file", "-b", release / "mm-chat"], text=True)
        if name == "linux" and not (
            kind.startswith("ELF 64-bit LSB")
            and "aarch64" in kind
            and "statically linked" in kind
        ):
            raise ValueError(f"Unexpected Linux binary: {kind}")
        if name == "mac" and not ("Mach-O" in kind and "arm64" in kind):
            raise ValueError(f"Unexpected macOS binary: {kind}")
    return release


def check_output(out, targets):
    for name in targets:
        folder = out / name
        if folder.is_symlink() or any(
            os.path.lexists(folder / p) for p in artifacts(name)
        ):
            raise ValueError(f"Choose a fresh output for {name}")


def publish(name, release, out):
    check_output(out, [name])
    dest = out / name
    dest.mkdir(mode=0o700, exist_ok=True)
    for filename in artifacts(name):
        src = release / filename
        dst = dest / filename
        os.link(src, dst)
        print(digest(dst), dst, flush=True)


def build(out, targets, cache=None, ndk=None, fetch=False, voice=False):
    if sys.platform != "darwin":
        raise ValueError("Run on Apple Silicon macOS")
    if "linux" in targets and not cache:
        raise ValueError("Supply --linux-cache for the Linux target")
    if "android" in targets:
        android_tools(ndk)
    check_output(out, targets)
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out, prefix=".chat-build-") as tmp:
        work = Path(tmp)
        env = environment(work)
        info = subprocess.check_output(["rustc", "-vV"], text=True, env=env, cwd=work)
        if f"host: {HOST}\n" not in info or f"release: {VERSION}\n" not in info:
            raise ValueError(f"Select Rust {VERSION} for {HOST}")
        project = snapshot(work)
        homes = [Path(os.environ.get("CARGO_HOME", Path.home() / ".cargo")).resolve()]
        if "linux" in targets:
            linux_tools(work, cache)
            homes.append(cache / "cargo")
        seed_cache(work, homes)
        if fetch:
            for name in targets:
                subprocess.run(
                    ["cargo", "tree", "--locked", "--target", TARGETS[name]],
                    env=dict(env, CARGO_NET_OFFLINE="false"),
                    cwd=project,
                    stdout=subprocess.DEVNULL,
                    check=True,
                )
        if "mac" in targets:
            prepare_mac(work)
        for name in targets:
            release = compile_one(name, work, env, ndk, voice)
            publish(name, release, out)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--target", choices=TARGETS, nargs="+", default=list(TARGETS))
    parser.add_argument("--ndk", type=Path, default=os.environ.get("ANDROID_NDK_HOME"))
    parser.add_argument("--linux-cache", type=Path)
    parser.add_argument(
        "--voice", action="store_true", help="Build the optional foreground call lab"
    )
    parser.add_argument(
        "--fetch-missing",
        action="store_true",
        help="Allow Cargo to download missing locked crates into private scratch",
    )
    args = parser.parse_args()
    try:
        build(
            args.output.resolve(),
            list(dict.fromkeys(args.target)),
            args.linux_cache.resolve() if args.linux_cache else None,
            args.ndk.resolve() if args.ndk else None,
            args.fetch_missing,
            args.voice,
        )
    except (
        OSError,
        ValueError,
        tarfile.TarError,
        subprocess.CalledProcessError,
    ) as error:
        sys.exit(f"Chat build failed. {error}")


if __name__ == "__main__":
    main()
