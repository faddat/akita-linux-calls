# SPDX-License-Identifier: GPL-2.0-only
"""Host-only loader timer fixtures. No physical devices, VM, USB or real reboot API."""

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

NATIVE = Path(__file__).resolve().parents[1]
RELEASE = "7.3.0-rc6-akita-lab2-03014b76-display330-tmu"
PMU = "soc@0/system-controller@15460000"
DT = Path("sys/firmware/devicetree/base")
MODES = Path("sys/class/reboot-mode/syscon-reboot-mode/reboot_modes")
DRIVER = Path("sys/bus/platform/drivers/syscon-reboot-mode/device/of_node")
CHECK = NATIVE / "check-loader-timeout.sh"


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


@unittest.skipUnless(shutil.which("cc"), "C compiler unavailable")
class LoaderTimer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        area = tempfile.TemporaryDirectory()
        cls.addClassCleanup(area.cleanup)
        cls.binary = Path(area.name) / "fixture"
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                        NATIVE / "tests/loader-timeout-fixture.c", "-o", cls.binary], check=True)
        if shutil.which("nm"):
            symbols = subprocess.check_output(["nm", "-u", cls.binary], text=True)
            if "syscall" in symbols or "reboot" in symbols:
                raise AssertionError("unexpected reboot API in fixture")

    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = root = Path(area.name)
        self.timer = root / "run/akita/loader-timeout"
        self.timer.parent.mkdir(parents=True)
        self.mode = mode = root / DT / PMU / "reboot-mode"
        write(root / DT / "compatible", b"google,zuma-akita\0google,zuma\0")
        write(root / DT / PMU / "compatible", b"google,zuma-pmu\0")
        write(mode / "compatible", b"syscon-reboot-mode\0")
        write(mode / "offset", (0x810).to_bytes(4, "big"))
        write(mode / "mode-bootloader", (0xfc).to_bytes(4, "big"))
        write(root / "proc/cmdline", b"rdinit=/init reboot=warm panic=10\n")
        write(root / "sys/kernel/reboot/mode", b"warm\n")
        write(root / MODES, b"bootloader fastboot recovery\n\0")
        (root / DRIVER).parent.mkdir(parents=True)
        (root / DRIVER).symlink_to(mode, target_is_directory=True)

    def run_fake(self, *expected, request=False, **controls):
        self.timer.unlink(missing_ok=True)
        process = subprocess.run([self.binary], cwd=self.root, text=True, capture_output=True,
                                 timeout=4, env={"PATH": os.environ["PATH"], **controls})
        self.assertEqual(process.stdout, "fake bootloader request at 600\n" if request else "")
        self.assertEqual(self.timer.read_text().splitlines() if self.timer.exists() else [], list(expected))
        self.assertEqual(process.returncode, 0 if "disarmed verified-root" in expected else 1)

    def test_single_request_even_when_restart_returns(self):
        self.run_fake("armed 600", "expired requesting-bootloader", "request-returned", request=True)

    def test_verified_marker_wins_at_deadline(self):
        for tick in ("1", "599", "600"):
            with self.subTest(tick=tick):
                (self.root / "run/akita/ready").unlink(missing_ok=True)
                self.run_fake("armed 600", "disarmed verified-root", READY_AT=tick)

    def test_incomplete_upload_does_not_reset_deadline(self):
        write(self.root / "run/akita/receiving/part", b"incomplete")
        self.run_fake("armed 600", "expired requesting-bootloader", "request-returned", request=True)

    def test_unavailable_or_changed_clock(self):
        self.run_fake("unarmed clock", NO_CLOCK="1")
        self.run_fake("armed 600", "disarmed clock-error", TIMER_FAILED="1")

    def test_missing_or_changed_binding(self):
        self.run_fake("armed 600", "unarmed syscon-driver", LOSE_DRIVER="1")
        self.run_fake("unarmed syscon-driver")
        (self.root / DRIVER).symlink_to(self.root / DT, target_is_directory=True)
        self.run_fake("unarmed syscon-driver")

    def test_no_bootloader_mode(self):
        for data in (b"recovery fastboot\n", b"not-bootloader\n", b"bootloader\0other\n"):
            write(self.root / MODES, data)
            self.run_fake("unarmed syscon-driver")
        (self.root / MODES).unlink()
        self.run_fake("unarmed syscon-driver")

    def test_wrong_kernel_or_board(self):
        self.run_fake(WRONG_CONTEXT="1")
        for board in (b"google,zuma-husky\0google,zuma\0", b"google,zumapro-komodo\0google,zumapro\0",
                      b"linux,dummy-virt\0", b"google,zuma-akita\0google,zuma\0linux,dummy-virt\0"):
            write(self.root / DT / "compatible", board)
            self.run_fake("unarmed board")

    def test_bad_reboot_properties(self):
        for name, data in (("offset", b"\x10\x08\0\0"), ("mode-bootloader", b"\0\0\0\xfa"),
                           ("mode-bootloader", b"\xfc"), ("compatible", b"other\0")):
            prop = self.mode / name
            original = prop.read_bytes()
            prop.write_bytes(data)
            self.run_fake("unarmed device-tree")
            prop.write_bytes(original)

    def test_warm_boot_guards(self):
        cmd = self.root / "proc/cmdline"
        for data in (b"reboot=cold", b"rdinit=/init", b"reboot=warm reboot=cold", b"reboot=warm --",
                     b"akita.lab=virt reboot=warm", b"reboot=warm reboot=warm"):
            cmd.write_bytes(data)
            self.run_fake("unarmed warm-reboot")
        cmd.write_bytes(b"reboot=warm")
        (self.root / "sys/kernel/reboot/mode").write_bytes(b"cold\n")
        self.run_fake("unarmed warm-reboot")


@unittest.skipUnless(all(shutil.which(tool) for tool in ("fdtget", "dtc", "fdtput")), "DT tools unavailable")
class BuildGuard(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        root = Path(area.name)
        self.release = root / "include/config/kernel.release"
        write(self.release, f"{RELEASE}\n".encode())
        self.config = root / ".config"
        self.config.write_text("".join(f"CONFIG_{key}=y\n" for key in (
            "ARM64", "SYSFS", "OF_KOBJ", "EXYNOS_PMU", "REBOOT_MODE", "SYSCON_REBOOT_MODE"
        )) + "# CONFIG_SCSI_UFSHCD is not set\n")
        self.dtb = root / "arch/arm64/boot/dts/exynos/google/zuma-akita.dtb"
        self.dtb.parent.mkdir(parents=True)
        subprocess.run(["dtc", "-q", "-I", "dts", "-O", "dtb", "-o", self.dtb, "-"],
                       check=True, text=True, input="""/dts-v1/;
        / {
            compatible = "google,zuma-akita", "google,zuma";
            chosen { bootargs = "rdinit=/init reboot=warm"; };
            soc@0 {
                system-controller@15460000 {
                    compatible = "google,zuma-pmu";
                    reboot-mode {
                        compatible = "syscon-reboot-mode";
                        offset = <0x810>;
                        mode-bootloader = <0xfc>;
                    };
                };
            };
        };
        """)

    def verify(self, expected, value="600"):
        env = {"PATH": os.environ["PATH"]}
        if value is not None:
            env["AKITA_LOADER_TIMEOUT"] = value
        result = subprocess.run([CHECK, self.release], capture_output=True, env=env, timeout=5)
        self.assertEqual(result.returncode == 0, expected, result.stderr)

    def test_explicit_pin(self):
        self.verify(True)
        for value in (None, "", "0", "60", "600 ", "6000"):
            self.verify(False, value)
        for release in ("7.3.0-rc6-husky-ram-03014b76", "7.3.0-rc6-akita-lab-other"):
            self.release.write_text(release)
            self.verify(False)

    def test_module_is_too_late(self):
        self.config.write_text(self.config.read_text().replace("SYSCON_REBOOT_MODE=y", "SYSCON_REBOOT_MODE=m"))
        self.verify(False)

    def test_dt_rejected_before_packaging(self):
        original = self.dtb.read_bytes()
        mode = "/" + PMU + "/reboot-mode"
        for kind, node, name, value in (
            ("x", mode, "mode-bootloader", "fa"), ("x", mode, "offset", "0"),
            ("s", mode, "status", "disabled"), ("s", "/", "compatible", "google,zuma-husky"),
            ("s", "/chosen", "bootargs", "reboot=warm reboot=cold"),
        ):
            self.dtb.write_bytes(original)
            subprocess.run(["fdtput", "-t", kind, self.dtb, node, name, value], check=True)
            self.verify(False)


class InitHooks(unittest.TestCase):
    def test_only_akita_arms_and_failure_allows_handoff(self):
        init = (NATIVE / "init").read_text()
        start = init[init.index('  if [ "$target" = akita ]'):init.index("  prefix=16")]
        finish = init[init.index('if [ -n "$timeout_pid" ]'):init.index("# Allow the SSH")]
        self.assertLess(init.index("storage visible:"), init.index(start))
        self.assertLess(init.index(start), init.index("mount -t configfs"))
        self.assertLess(init.index("while [ ! -f /run/akita/ready"), init.index(finish))
        self.assertLess(init.index(finish), init.index("mount -o move"))
        # Only these two extracted fragments run, with a local fake child.
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "timer"
            script = ('timeout_pid=; target=$1; say() { :; }\n' +
                      start.replace("/sbin/akita-loader-timeout", "./timer") + finish + "echo handoff\n")

            def run(target):
                return subprocess.check_output(["sh", "-eu", "-c", script, "test", target],
                                               text=True, cwd=td, timeout=3)

            self.assertEqual(run("akita"), "handoff\n")
            fake.write_text("#!/bin/sh\necho timer\nexit 1\n")
            fake.chmod(0o700)
            for board in ("virt", "husky", "komodo"):
                self.assertEqual(run(board), "handoff\n")
            self.assertEqual(run("akita"), "timer\nhandoff\n")


if __name__ == "__main__":
    unittest.main()
