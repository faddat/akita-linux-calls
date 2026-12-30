# SPDX-License-Identifier: GPL-2.0-only
"""Offline compact RAM boot fixtures. No VM, mounts, network, block devices or elevated privileges."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest


COMPACT = Path(__file__).resolve().parents[1] / "compact"
BUILD = (COMPACT / "build-initramfs.sh").read_text()
INIT = (COMPACT / "init").read_text()
RELEASE = "7.3.0-rc6-akita-lab2-03014b76-display330-tmu"
VIRT = b"linux,dummy-virt\0"
AKITA = b"google,zuma-akita\0google,zuma\0"
ARGS = "console=null rdinit=/init akita.lab=virt akita.panel=portrait akita.peer=1"
ROOT = b"hsqs" + bytes(range(256)) * 32
SPEC = f"{len(ROOT)} {hashlib.sha256(ROOT).hexdigest()}\n"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode())


# Exercise the actual guard and handoff code with paths relative to a synthetic
# root. Only the explicitly listed harmless utilities are reachable on PATH.
BODY = INIT[INIT.index("release="):INIT.index("say SWITCH_ROOT")]
BODY = re.sub(r"(?<![\w./])/(?=(?:etc|newroot|run|dev|sys|proc|root\.sqfs)\b)", "./", BODY)
STUBS = r"""
set -eu
umask 077
say() { printf '%s\n' "$1"; }
stop() { say "STOP $1"; exit 71; }
uname() { printf '%s\n' "$KERNEL"; }
stat() { wc -c <"$3" | tr -d ' '; }
ip() {
    printf 'ip %s\n' "$*" >>events
    case "$*" in
        '-4 route show') printf '%s\n' "$V4" ;;
        '-6 route show') printf '%s\n' "$V6" ;;
    esac
}
blockdev() {
    [ "$*" = '--setro ./dev/mtdblock0' ]
    printf '1\n' >sys/block/mtdblock0/ro
}
mount() {
    printf 'mount %s\n' "$*" >>events
    if [ "$LATE" = yes ] && [ "$2" = overlay ]; then mkdir sys/block/sda; fi
}
"""


class InitTests(unittest.TestCase):
    def simulate(self, *, board=VIRT, cmdline=ARGS, kernel=RELEASE, stored=RELEASE+"\n",
                 spec=SPEC, root=ROOT, blocks=(), flash="0.flash", address=None,
                 driver="virtio_net", extra=False, v4="", v6="", late=False,
                 lower="ro", overlay="rw", link=False, stop=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        for item in ("run/akita", "newroot/sys", "newroot/dev", "newroot/run", "newroot/proc",
                     "sys/class/net/lo", "sys/block/ram0", "sys/block/loop1", "sys/block/zram2", "tools"):
            (folder / item).mkdir(parents=True)
        for program in ("cmp", "cat", "grep", "readlink", "wc", "tr", "mkdir", "mv", "chmod", "sha256sum"):
            binary = shutil.which(program)
            if not binary:
                self.skipTest(f"Missing test tool {program}")
            (folder / "tools" / program).symlink_to(binary)
        write(folder / "proc/device-tree/compatible", board)
        write(folder / "proc/cmdline", cmdline + "\n")
        write(folder / "proc/mounts", f"loop0 ./run/akita/lower squashfs {lower},nodev 0 0\n"
              f"overlay ./newroot overlay {overlay},relatime 0 0\n")
        write(folder / "etc/kernel.release", stored)
        write(folder / "root.sqfs", root)
        write(folder / "etc/root.spec", spec)
        write(folder / "newroot/usr/lib/systemd/systemd", "fixture")
        (folder / "newroot/usr/lib/systemd/systemd").chmod(0o755)
        if link:
            (folder / "newroot/run").rmdir()
            (folder / "newroot/run").symlink_to("dev")
        for device in blocks:
            (folder / "sys/block" / device).mkdir()
        write(folder / "sys/class/mtd/mtd0/name", flash + "\n")
        if address:
            write(folder / "sys/class/net/eth0/address", address + "\n")
            path = folder / "sys/class/net/eth0/device"
            path.mkdir()
            (path / "driver").symlink_to(f"../../bus/virtio/drivers/{driver}")
            write(folder / "proc/sys/net/ipv6/conf/eth0/disable_ipv6", "0\n")
        if extra:
            (folder / "sys/class/net/eth1/device").mkdir(parents=True)
        result = subprocess.run(
            ["/bin/sh", "-s"], cwd=folder, input=STUBS + BODY, text=True, capture_output=True, timeout=5,
            env={"PATH": str(folder / "tools"), "KERNEL": kernel, "V4": v4, "V6": v6,
                 "LATE": "yes" if late else "no"})
        self.assertEqual(result.returncode, 71 if stop else 0, result.stdout + result.stderr)
        if stop:
            self.assertIn(f"STOP {stop}\n", result.stdout)
        else:
            self.assertIn("EMBEDDED_VERIFIED", result.stdout)
            self.assertEqual(("LAN_READY" in result.stdout), bool(board == VIRT and address))
            meta = folder / "run/akita"
            self.assertEqual((meta / "boot-source").read_bytes(), b"embedded\n")
            self.assertEqual((meta / "model").read_bytes(), b"virt\n" if board == VIRT else b"akita\n")
            self.assertEqual({p.name for p in meta.iterdir()},
                             {"boot-source", "model", "root.sqfs", "lower", "upper", "work"})
            self.assertEqual((meta / "root.sqfs").read_bytes(), ROOT)
            self.assertEqual(stat.S_IMODE((meta / "upper").stat().st_mode), 0o755)
        return folder

    def test_no_nic_or_physical_network_dependency(self):
        for board, cmdline in ((VIRT, ARGS), (AKITA, "console=null rdinit=/init reboot=warm")):
            folder = self.simulate(board=board, cmdline=cmdline)
            events = (folder / "events").read_text()
            self.assertNotIn("eth0", events)
            self.assertNotIn("addr add", events)
            self.assertIn("mount -t squashfs -o loop,ro,nodev", events)

    def test_both_peers_get_only_their_lan_address(self):
        for peer in (1, 2):
            folder = self.simulate(cmdline=ARGS[:-1]+str(peer), address=f"52:54:00:aa:77:0{peer}",
                                   blocks=("mtdblock0",))
            self.assertEqual((folder / "sys/block/mtdblock0/ro").read_text(), "1\n")
            self.assertEqual((folder / "proc/sys/net/ipv6/conf/eth0/disable_ipv6").read_text(), "1\n")
            self.assertEqual((folder / "events").read_text().splitlines()[:5], [
                "ip link set lo up", "ip link set eth0 up", f"ip addr add 10.77.0.{peer}/24 dev eth0",
                "ip -4 route show", "ip -6 route show",
            ])

    def test_exact_board_release_and_virtual_selectors(self):
        for board in (AKITA[:-1], VIRT[:-1], AKITA + VIRT, VIRT + b"\0", b"google,zuma-husky\0google,zuma\0"):
            self.simulate(board=board, stop="board")
        for flags in ("", ARGS[:-1]+"3", ARGS+" akita.peer=1", ARGS+" akita.panel=landscape",
                      ARGS.replace("akita.lab=virt", "xakita.lab=virt"), ARGS.replace("akita.panel=portrait", "")):
            self.simulate(cmdline=flags, stop="flags")
        self.simulate(board=AKITA, stop="flags")
        self.simulate(kernel=RELEASE[:-4], stop="kernel")
        self.simulate(stored=RELEASE+"\n\n", stop="kernel")

    def test_storage_must_stay_ram_only(self):
        for name in ("sda", "vda", "mmcblk0", "nvme0n1", "loopX", "ram1x", "mtdblock1"):
            self.simulate(blocks=(name,), stop="storage")
        self.simulate(late=True, stop="storage")
        self.simulate(board=AKITA, cmdline="", blocks=("mtdblock0",), stop="storage")
        self.simulate(blocks=("mtdblock0",), flash="another-bank", stop="storage")

    def test_integrity_checked_before_any_mount_or_network(self):
        for opts in ({"root": ROOT[:-1]}, {"root": b"x" + ROOT[1:]},
                     {"spec": "1 " + SPEC.split()[1] + "\n"}, {"spec": SPEC + "extra\n"}):
            folder = self.simulate(**opts, stop="integrity")
            self.assertFalse((folder / "events").exists())
            self.assertFalse((folder / "run/akita/boot-source").exists())

    def test_no_control_nic_foreign_mac_extra_device_or_gateway(self):
        self.simulate(address="52:54:00:ab:22:01", stop="network")
        self.simulate(address="52:54:00:aa:77:02", stop="network")
        self.simulate(address="52:54:00:aa:77:01", driver="other", stop="network")
        self.simulate(extra=True, stop="network")
        self.simulate(v4="default via 10.77.0.2 dev eth0", stop="route")
        self.simulate(v6="::/0 dev eth0", stop="route")

    def test_mount_policy(self):
        self.simulate(lower="rw", stop="lower")
        self.simulate(overlay="ro", stop="overlay")
        self.simulate(link=True, stop="mountpoint")

    def test_no_terminal_loader_or_persistent_credentials(self):
        subprocess.run(["/bin/sh", "-n", COMPACT / "init"], check=True)
        subprocess.run(["/bin/bash", "-n", COMPACT / "build-initramfs.sh"], check=True)
        self.assertIn("exec </dev/null >/dev/null 2>&1", INIT)
        self.assertIn("mode=0755,nosuid,nodev,size=512M", INIT)
        self.assertIn("exec switch_root /newroot /usr/lib/systemd/systemd", INIT)
        self.assertNotRegex(INIT + BUILD,
                            r"dropbear|ssh|authorized_keys|/bin/sh\b|/dev/tty|</dev/console|/transport|usb0|configfs")


# Exercise the packaging pipeline on tiny synthetic inputs. Only the ARM
# platform, BusyBox executable, and SquashFS inspection are fixtures. On
# macOS adapt GNU cpio's arguments to its BSD equivalent for a real newc.
BUILD_STUBS = r"""
uname() { if [[ $1 == -m ]]; then echo aarch64; else echo Linux; fi; }
file() { printf 'ELF 64-bit LSB executable, ARM aarch64, %s\n' "$LINKAGE"; }
stat() {
    if [[ $4 == */initramfs.cpio.lz4 && -n $LENGTH ]]; then printf '%s\n' "$LENGTH"
    else command stat "$@"; fi
}
unsquashfs() {
    if [[ $1 == -s ]]; then return 0; fi
    [[ $1 == -cat ]] || return 1
    case "$3" in
        etc/shadow) printf 'root:!:0:0:99999:7:::\nhandset:%s:0:0:99999:7:::\n' "$LOCK" ;;
        etc/machine-id) printf '%s' "$MACHINE_ID" ;;
        *) return 1 ;;
    esac
}
"""
BSD_CPIO = r"""
cpio() {
    [[ $* == '-o --quiet --null --reproducible --owner=0:0 -H newc' ]] || return 1
    command cpio -o -0 -H newc -R 0:0
}
"""


@unittest.skipUnless(shutil.which("cpio") and shutil.which("lz4"), "cpio and lz4 required")
class BuilderTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.folder = Path(area.name)
        self.root = self.folder / "fixture root.sqfs"
        self.release = self.folder / "kernel.release"
        self.out = self.folder / "fresh output"
        self.image = self.out / "initramfs.cpio.lz4"
        self.script = self.folder / "build-initramfs.sh"
        tools = self.folder / "tools"
        tools.mkdir()
        stubs = BUILD_STUBS
        if sys.platform == "darwin":
            stubs += BSD_CPIO
            for name in ("stat", "realpath", "mktemp", "install", "sort", "touch", "head", "sha256sum"):
                binary = shutil.which("g" + name)
                if not binary:
                    self.skipTest("GNU coreutils required by the cross-platform archive fixture")
                (tools / name).symlink_to(binary)
        self.env = dict(PATH=f"{tools}:{os.environ['PATH']}", LOCK="!", MACHINE_ID="", LENGTH="",
                        LINKAGE="statically linked", FIXTURE=str(self.folder))
        write(self.root, ROOT)
        write(self.release, RELEASE + "\n")
        write(self.folder / "init", INIT)
        write(self.folder / "busybox", "#!/bin/sh\nprintf '%s\\n' sh blockdev cat chmod cmp grep ip "
              "mkdir mount mv readlink sha256sum sleep stat switch_root uname\n")
        (self.folder / "busybox").chmod(0o755)
        adapted = BUILD.replace("$EUID != 0", "1 != 0").replace(
            "busybox=/bin/busybox", 'busybox="$FIXTURE/busybox"')
        write(self.script, stubs + adapted)

    def build(self, *, success=False, **env):
        result = subprocess.run(["/bin/bash", self.script, self.root, self.release, self.out],
                                cwd=self.folder, env={**self.env, **env}, capture_output=True, timeout=15)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        if not success:
            self.assertFalse(self.image.exists())
            if self.out.is_dir():
                self.assertFalse(list(self.out.iterdir()))
                self.out.rmdir()

    def test_private_legacy_frame_and_newc_contents(self):
        self.build(success=True)
        self.assertEqual(list(self.out.iterdir()), [self.image])
        self.assertEqual(stat.S_IMODE(self.out.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.image.stat().st_mode), 0o600)
        self.assertEqual(self.image.read_bytes()[:4], bytes.fromhex("02214c18"))
        raw = subprocess.check_output(["lz4", "-q", "-d", "-c", self.image], timeout=10)
        files = {}
        pos = 0
        while True:
            self.assertEqual(raw[pos:pos+6], b"070701")
            fields = [int(raw[pos+6+i*8:pos+14+i*8], 16) for i in range(13)]
            mode, length, width = fields[1], fields[6], fields[11]
            self.assertEqual(fields[2:4], [0, 0])
            pos += 110
            name = raw[pos:pos+width-1].decode().removeprefix("./")
            if name == "TRAILER!!!":
                break
            pos = (pos + width + 3) & ~3
            data = raw[pos:pos+length]
            if stat.S_ISREG(mode):
                files[name] = data
                if name == "init":
                    self.assertEqual(stat.S_IMODE(mode), 0o755)
            elif stat.S_ISLNK(mode):
                self.assertTrue(name.startswith("bin/") and name != "bin/sh")
                self.assertEqual(data, b"busybox")
            else:
                self.assertTrue(stat.S_ISDIR(mode))
            pos = (pos + length + 3) & ~3
        self.assertEqual(files, {
            "init": INIT.encode(), "bin/busybox": (self.folder / "busybox").read_bytes(),
            "etc/kernel.release": (RELEASE + "\n").encode(), "etc/root.spec": SPEC.encode(), "root.sqfs": ROOT,
        })
        self.assertEqual(self.root.read_bytes(), ROOT)

    def test_reject_dynamic_binary_credentials_and_excess(self):
        self.build(LINKAGE="dynamically linked")
        self.build(LOCK="!stored-password-material")
        self.build(MACHINE_ID="present")
        self.build(LENGTH="66900001")
        self.build(LENGTH="66900000", success=True)

    def test_reject_untrusted_paths_release_and_existing_output(self):
        self.release.write_text(RELEASE + "\nextra")
        self.build()
        self.release.write_text(RELEASE + "\n")
        self.root = Path(self.root.name)
        self.build()
        self.root = self.folder / "linked"
        self.root.symlink_to("fixture root.sqfs")
        self.build()
        self.root = self.folder / "fixture root.sqfs"
        self.out.write_text("preserve")
        self.build()
        self.assertEqual(self.out.read_text(), "preserve")


if __name__ == "__main__":
    unittest.main()
