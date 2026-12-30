# SPDX-License-Identifier: GPL-2.0-only
"""Assemble the small, fixed chat profile from a trusted private ARM64 stage."""
import argparse
import os
from pathlib import Path
import runpy
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
NATIVE = HERE.parent
PAYLOAD = runpy.run_path(str(NATIVE / "apps/payload.py"))
READ = PAYLOAD["VERIFY"]["read_file"]
SELECT = runpy.run_path(str(HERE / "select_root.py"))["select_root"]
TOOLS = runpy.run_path(str(HERE / "apps/catalog.py"))
LIB = Path("usr/local/lib/akita/compact")
UNITS = Path("etc/systemd/system")
SCHEMAS = Path("usr/share/glib-2.0/schemas")
FAVORITE = "org.manjaro.MobileChat.desktop"
PHOSH_OVERRIDE = Path("usr/lib/systemd/user/sm.puri.Phosh.service.d")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def voice_helper(binary):
    # Catch a mistakenly selected text build without running an ELF as root.
    # These strings do not replace verification against the trusted digest.
    require(b"--voice-version" in binary and b"voice_frame" in binary,
            "Silent calls need a voice-enabled chat helper")


def write(root, path, content, mode=0o644, *, replace=False):
    dest = root / path
    parent = dest.parent
    require(root in dest.parents and parent.resolve(strict=True) == parent and
            parent.stat().st_uid == 0 and not parent.stat().st_mode & 0o022, "Unsafe stage path")
    if replace:
        require(dest.is_file() and not dest.is_symlink() and dest.stat().st_nlink == 1,
                "Expected an existing copy")
        dest.unlink()
    with dest.open("xb") as f:
        f.write(content)
        os.fchmod(f.fileno(), mode)


def schema(source, *, wifi=False, desktop=False, builtin=False):
    # Compile from the actual package schemas in a private copy. Avoid stale
    # favorites from the larger image on first launch.
    with tempfile.TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        for item in (source / SCHEMAS).iterdir():
            if item.name.endswith((".xml", ".gschema.override")) and not item.name.startswith("99_akita"):
                write(scratch, item.name, READ(item, 2 << 20))
        launchers = [FAVORITE] + (["org.manjaro.MobileWifi.desktop"] if wifi else [])
        extra, adaptive = TOOLS["preferences"](wifi=wifi) if builtin else ([], [])
        settings = f"""[sm.puri.phosh]
favorites={launchers + extra!r}
force-adaptive={launchers + adaptive!r}
[sm.puri.phoc]
scale-to-fit=true
[org.gnome.system.location]
enabled=false
[org.gnome.desktop.interface]
color-scheme='prefer-dark'
[org.gnome.desktop.background]
picture-uri=''
picture-uri-dark=''
primary-color='#103b49'
secondary-color='#071522'
color-shading-type='vertical'
"""
        if desktop:
            profile = runpy.run_path(str(NATIVE / "apps/profile.py"))
            settings = profile["settings"](chat=True, wifi=wifi, extra=adaptive)
        write(scratch, "99_akita-compact.gschema.override", settings.encode())
        subprocess.run(["glib-compile-schemas", "--strict", str(scratch)], check=True, timeout=30)
        return READ(scratch / "gschemas.compiled", 8 << 20)


def app_spec(app_pack, *, program="unsquashfs"):
    path, digest = app_pack
    return runpy.run_path(str(HERE / "desk/verify_pack.py"))["verify"](Path(path), digest, program=program)


def configure(root, source, build, mode, ncm, files, *, wireless=None, silent=False, pack=None, builtin=False):
    require(not silent or mode == "virt", "Silent calls require the virtual pair")
    require(pack is None or mode == "virt" or ncm, "The Akita app pack requires USB networking")
    require(mode in ("virt", "akita") and (mode == "akita" or (not ncm and wireless is None)),
            "Unsupported compact mode")
    require(PAYLOAD["EXE"] in files, "Expected a verified chat release")
    launcher = "enroll-client-virt" if mode == "virt" else "akita-enroll-client"
    for item in (LIB.parent, UNITS, UNITS / "multi-user.target.wants", Path("usr/share/fonts"), PHOSH_OVERRIDE.parent):
        dest = root / item
        require(dest.resolve(strict=True) == dest and dest.is_dir() and dest.stat().st_uid == 0
                and not dest.stat().st_mode & 0o022, "Unsafe application layout")
    PAYLOAD["install"](root, files)
    if mode == "virt":
        write(root, PAYLOAD["LIB"] / "preview_pair.py",
              READ(PAYLOAD["SOURCE"] / "preview_pair.py", 1 << 20))
        if silent:
            write(root, PAYLOAD["LIB"] / "voice_demo.py", READ(HERE / "voice_demo.py", 1 << 20))
            write(root, PAYLOAD["LIB"] / "voice_fixture.py",
                  READ(PAYLOAD["SOURCE"] / "tests/synthetic_app.py", 1 << 20))
            write(root, PAYLOAD["LAUNCHER"], READ(HERE / "SilentCalls.desktop", 1 << 20), replace=True)
    # Ask the pinned Phosh itself to lock from its first frame, also on restart.
    (root / PHOSH_OVERRIDE).mkdir(mode=0o755)
    write(root, PHOSH_OVERRIDE / "10-locked.conf",
          b"[Service]\nExecStart=\nExecStart=/usr/lib/phosh/phosh --locked\n")
    (root / LIB).mkdir(mode=0o755)
    if builtin:
        (root / TOOLS["LIB"]).mkdir(mode=0o755)
        for name, (asset, perms) in TOOLS["additions"](pack=pack is not None).items():
            write(root, name, READ(asset, 1 << 20) if isinstance(asset, Path) else asset, perms)
    (root / "usr/share/fonts/noto").mkdir(mode=0o755)
    write(root, "etc/akita-compact-mode", (mode + "\n").encode(), 0o444)
    for binary, dest in ((launcher, "enroll-client"), ("enroll-supervisor", "enroll-supervisor")):
        write(root, LIB / dest, READ(build / binary, 1 << 20, executable=True), 0o755)
    write(root, LIB / "first_boot.py", READ(HERE / "first_boot.py", 1 << 20))
    write(root, LIB.parent / "connector.py", READ(NATIVE / "connector.py", 1 << 20))
    write(root, "usr/local/bin/akita-start-seat", READ(NATIVE / "start_seat.py", 1 << 20), 0o755, replace=True)
    write(root, SCHEMAS / "gschemas.compiled",
          schema(source, wifi=wireless is not None, desktop=pack is not None, builtin=builtin), replace=True)
    # Small font and QR generator for the offline invite screen.
    for file, permissions in (("usr/share/fonts/noto/NotoSansKhmer-Regular.ttf", 0o644),
                              ("usr/bin/qrencode", 0o755), ("usr/lib/libqrencode.so.4.1.1", 0o755)):
        write(root, file, READ(source / file, 2 << 20), permissions)
    (root / "usr/lib/libqrencode.so.4").symlink_to("libqrencode.so.4.1.1")
    if ncm:
        write(root, LIB / "ncm.py", READ(HERE / "ncm.py", 1 << 20))
    if pack is not None:
        (root / LIB / "desk").mkdir(mode=0o755)
        for name in ("boot.py", "link.py", "transfer.py"):
            write(root, LIB / "desk" / name, READ(HERE / "desk" / name, 1 << 20))
        write(root, LIB / "desk/apps.spec", pack, 0o444)
        name = "akita-app-pack.service"
        write(root, UNITS / name, READ(HERE / "desk" / name, 8192))
        # The oneshot returns success for ordinary compact fallback. A hard
        # failure or timeout must block login with an indeterminate /usr.
        gate = root / UNITS / "akita-compact.service.requires"
        gate.mkdir(mode=0o755)
        (gate / name).symlink_to("../" + name)
    for unit in ["akita-compact", "akita-keypad"] + (["akita-compact-ncm"] if ncm else []):
        name = unit + ".service"
        write(root, UNITS / name, READ(HERE / name, 8192))
        if unit != "akita-keypad":
            (root / UNITS / "multi-user.target.wants" / name).symlink_to("../" + name)
    if wireless is not None:
        wlan = runpy.run_path(str(HERE / "wlan/staging.py"))
        wlan["install"](root, source, *wireless)
    # Check ABI compatibility of the Debian-built keypad against the
    # selected Manjaro release. No UI, login, account or network is opened.
    for binary in [LIB / "enroll-client", LIB / "enroll-supervisor", Path("usr/bin/qrencode")]:
        subprocess.run(["chroot", "--userspec=1000:1000", str(root),
                        "/usr/lib/ld-linux-aarch64.so.1", "--list", "/" + str(binary)],
                       check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, timeout=15)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("mode", choices=["virt", "akita"])
    parser.add_argument("source", type=Path)
    parser.add_argument("build", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("--usb-network", action="store_true")
    parser.add_argument("--silent-calls", action="store_true")
    parser.add_argument("--built-in-apps", action="store_true")
    parser.add_argument("--wifi-lan", type=Path, nargs=2, metavar=("WIFI", "REGDB"))
    parser.add_argument("--app-pack", nargs=2, metavar=("APPS", "SHA256"))
    args = parser.parse_args()
    require(os.geteuid() == 0 and os.uname().machine == "aarch64" and os.uname().sysname == "Linux",
            "Run inside the disposable ARM64 Linux builder")
    require(args.mode == "akita" or (not args.usb_network and not args.wifi_lan),
            "Network hardware options require the Akita profile")
    require(not args.silent_calls or args.mode == "virt", "Silent calls require the virtual pair")
    require(not args.app_pack or args.mode == "virt" or args.usb_network, "App pack requires a private link")
    pack = app_spec(args.app_pack) if args.app_pack else None
    require(all(p.is_absolute() for p in (args.source, args.build, args.root)), "Use absolute paths")
    require("AKITA_CHAT_BINARY" in os.environ and "AKITA_SAMPLE_DIR" not in os.environ,
            "Expected a chat-only bundle")
    files = PAYLOAD["inputs"](os.environ)
    if args.silent_calls:
        voice_helper(files[PAYLOAD["EXE"]])
    os.umask(0o022)
    SELECT(args.source, args.root)
    configure(args.root, args.source, args.build, args.mode, args.usb_network, files,
              wireless=args.wifi_lan, silent=args.silent_calls, pack=pack, builtin=args.built_in_apps)
    print(f"Staged {args.mode} with local setup and Mobile Chat. "
          f"USB network {args.usb_network}. Wi-Fi panel {bool(args.wifi_lan)}.")


if __name__ == "__main__":
    main()
