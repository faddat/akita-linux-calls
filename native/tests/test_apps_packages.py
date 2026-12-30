# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the provisioning choices offline without root, pacman or mounts."""

from pathlib import Path
import shutil
import subprocess
import unittest


ROOTFS = Path(__file__).resolve().parents[2] / "rootfs"
PROVISION = (ROOTFS / "provision-manjaro-arm.sh").read_text()
REBUILD = (ROOTFS / "rebuild-manjaro-arm-rootfs.sh").read_text()
BASE = """systemd dbus python openssh iproute2 iputils sed networkmanager
wpa_supplicant linux-firmware alsa-lib alsa-utils baresip opus libsndfile
binutils gzip fakeroot zstd make""".split()
UI = "phosh phoc squeekboard gtk3 python-gobject".split()
APPS = """epiphany nautilus gnome-console phosh-mobile-settings gnome-control-center
gnome-calculator gnome-text-editor gnome-notes chatty gnome-contacts gnome-maps
gnome-calls snapshot loupe gnome-music clapper gnome-clocks gnome-calendar
gnome-system-monitor gnome-characters noto-fonts ttf-khmer noto-fonts-emoji xdg-user-dirs gst-plugins-base
gst-plugins-good gst-libav tracker3-miners xdg-desktop-portal-gtk""".split()


def simulate(*args, status=0):
    # Run only the argument and transaction blocks, with no external tools on PATH.
    options = PROVISION[PROVISION.index("stage=${1:-}"):PROVISION.index('if [[ "$(uname -m)"')]
    transaction = PROVISION[PROVISION.index("base_packages=("):]
    # The macOS Bash 3.2 fixture treats empty arrays as unset under nounset.
    stubs = r"""
set -e
usage() { :; }
pacman() { printf 'pacman %s\n' "$*"; return "$STATUS"; }
systemctl() { printf 'systemctl %s\n' "$*"; }
test() { printf 'test %s\n' "$*"; }
"""
    return subprocess.run(
        [shutil.which("bash"), "--noprofile", "--norc", "-s", "--", *args],
        input=stubs + options + transaction, env={"PATH": "/nonexistent", "STATUS": str(status)},
        capture_output=True, text=True, timeout=5,
    )


class AppsPackages(unittest.TestCase):
    def test_stages_install_once_and_report_only_requested_packages(self):
        for stage, packages in (("base", BASE), ("ui", UI), ("all", BASE + UI),
                                ("apps", BASE + UI + APPS)):
            with self.subTest(stage=stage):
                result = simulate(stage, "--yes")
                self.assertEqual(result.returncode, 0, result.stderr)
                lines = result.stdout.splitlines()
                self.assertEqual([line.split() for line in lines if line.startswith("pacman ")], [
                    ["pacman", "-Syu", "--needed", "--noconfirm", *packages],
                    ["pacman", "-Q", *packages],
                ])
                self.assertEqual("systemctl enable NetworkManager.service" in lines, stage != "ui")
                self.assertEqual("systemctl enable seatd.service" in lines, stage != "base")
                self.assertEqual("test -f /usr/lib/baresip/modules/opus.so" in lines, stage != "ui")

    def test_confirmation_and_invalid_arguments(self):
        result = simulate("apps")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("--noconfirm", result.stdout)
        for args in (("other",), ("apps", "--unknown")):
            result = simulate(*args)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")

    def test_failed_install_stops_before_enabling_services(self):
        result = simulate("apps", "--yes", status=17)
        self.assertEqual(result.returncode, 17)
        self.assertEqual(len(result.stdout.splitlines()), 1)
        self.assertTrue(result.stdout.startswith("pacman -Syu "))

    def test_rebuild_forwards_stage_to_the_same_provisioner(self):
        self.assertIn("stage=base\n", REBUILD)
        self.assertIn('case "$stage" in base|ui|all|apps)', REBUILD)
        self.assertIn('"$newdir" "$stage" "$cache_dir" "$provision_script"', REBUILD)
        self.assertIn("root=$1\nstage=$2\n", REBUILD)
        self.assertIn('install -m 0755 -- "$provision_script" "$inner_script"', REBUILD)
        self.assertIn('chroot "$root" /usr/bin/bash /tmp/provision-manjaro-arm.sh "$stage" --yes', REBUILD)


if __name__ == "__main__":
    unittest.main()
