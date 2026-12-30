# SPDX-License-Identifier: GPL-2.0-only
"""Exercise only synthetic bundles, serial streams and a mock emulator."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
import io
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from compact.wlan.sim import run as sim  # noqa: E402


LABELS = (b"QEMU_ONLY SOFTWARE_RADIOS MANJARO_ROOT SYSTEMD WPA2_AP DHCP_AND_DNS_SERVER SUPPLICANT "
          b"NETWORKMANAGER AP_PEER SEAT_USER SEAT_ACTIVE SEAT_MANAGER SEAT_SCAN SEAT_CONNECTING "
          b"SEAT_DHCP SEAT_DNS SEAT_VOLATILE SEAT_IROH_TWO_PEERS SEAT_DECLINED SEAT_WPA2_CHAT_IN "
          b"SEAT_WPA2_CHAT_OUT SEAT_RETIRED SEAT_SUCCESS").split() + [b"END OK"]
RECORDS = [b"[   23.305124] python3[81]: WL: " + label + b"\r\n" for label in LABELS]
OUTPUT = b"unrelated guest text\n" + b"".join(RECORDS)
ANDROID_ROOT = b"WL: ANDROID_ROOT\r\n"
ART_BRIDGE = b"WL: SEAT_ART_BRIDGE\r\n"
ART_OUTPUT = OUTPUT.replace(b"MANJARO_ROOT\r\n", b"MANJARO_ROOT\r\n" + ANDROID_ROOT)
ART_OUTPUT = ART_OUTPUT.replace(b"SEAT_IROH_TWO_PEERS\r\n", b"SEAT_IROH_TWO_PEERS\r\n" + ART_BRIDGE)


class Console(unittest.TestCase):
    def observe(self, data, *, code=None, width=7, art=False, voice=False):
        vm = Mock()
        vm.poll.return_value = vm.wait.return_value = code
        stream = io.BytesIO(data)
        intervals = []

        def select(inputs, _w, _x, timeout):
            intervals.append(timeout)
            return (inputs if stream.tell() < len(data) or code is not None else []), [], []

        with patch.object(sim.select, "select", select), patch.object(sim.os, "read", lambda *_: stream.read(width)), \
                patch.object(sim.time, "monotonic", return_value=1):
            sim.observe(vm, art=art, voice=voice)
        self.assertEqual(intervals[0], 180)
        self.assertEqual(intervals[-1], .5)

    def test_fragmented_success_and_clean_poweroff(self):
        self.observe(OUTPUT, width=1)
        self.observe(OUTPUT.replace(b"\r\n", b"\n"), code=0)

    def test_android_requires_both_additional_markers_in_order(self):
        root, bridge, serial = ANDROID_ROOT, ART_BRIDGE, ART_OUTPUT
        self.observe(serial, width=1, art=True)
        with self.assertRaises(ValueError):
            self.observe(serial)
        for invalid in (OUTPUT, serial.replace(root, b""), serial.replace(bridge, b""),
                        serial.replace(bridge, bridge*2), root + serial.replace(root, b""),
                        serial.replace(bridge, b"") + bridge, serial.replace(bridge, b"WL: SEAT_ART_FAIL\n"),
                        serial.replace(b"WL: SEAT_DECLINED\r\n", b""), serial + b"Kernel panic"):
            with self.subTest(size=len(invalid)), self.assertRaises(ValueError):
                self.observe(invalid, art=True)

    def test_voice_requires_both_calls_before_their_chat_markers(self):
        incoming = b"WL: SEAT_WPA2_VOICE_IN\r\n"
        outgoing = b"WL: SEAT_WPA2_VOICE_OUT\r\n"
        chat_in = RECORDS[LABELS.index(b"SEAT_WPA2_CHAT_IN")]
        chat_out = RECORDS[LABELS.index(b"SEAT_WPA2_CHAT_OUT")]
        for art, base in ((False, OUTPUT), (True, ART_OUTPUT)):
            serial = base.replace(chat_in, incoming + chat_in).replace(chat_out, outgoing + chat_out)
            self.observe(serial, width=1, art=art, voice=True)
            with self.assertRaises(ValueError):
                self.observe(serial, art=art)
            with self.assertRaises(ValueError):
                self.observe(serial, art=not art, voice=True)
            for invalid in (base, serial.replace(incoming, b""), serial.replace(outgoing, b""),
                            serial.replace(incoming, incoming*2), serial.replace(incoming, outgoing),
                            serial.replace(incoming + chat_in, chat_in + incoming),
                            serial.replace(outgoing + chat_out, chat_out + outgoing),
                            serial.replace(chat_in, b""), serial.replace(outgoing, b"WL: SEAT_VOICE_FAILED\n")):
                with self.subTest(art=art, size=len(invalid)), self.assertRaises(ValueError):
                    self.observe(invalid, art=art, voice=True)

    def test_reject_missing_reordered_and_repeated_steps(self):
        for index in range(len(RECORDS)):
            with self.subTest(index=index), self.assertRaises(ValueError):
                self.observe(OUTPUT.replace(RECORDS[index], b""))
        with self.assertRaises(ValueError):
            self.observe(OUTPUT.replace(RECORDS[1] + RECORDS[2], RECORDS[2] + RECORDS[1]))
        with self.assertRaises(ValueError):
            self.observe(OUTPUT + RECORDS[-1])

    def test_reject_failure_and_excess_serial_even_after_success(self):
        for suffix in (b"WL: REFUSED\r\n", b"WL: END FAIL\n", b"WL: UNEXPECTED\n", b"WL: ",
                       b"Kernel panic - halted", b"Oops: fatal", b"x" * 8193, (b"x\n" * (1 << 19))):
            with self.subTest(size=len(suffix)), self.assertRaises(ValueError):
                self.observe(OUTPUT + suffix, width=3 if len(suffix) < 8192 else 8192)
        with self.assertRaises(ValueError):
            self.observe(OUTPUT[:-1])
        with self.assertRaises(ValueError):
            self.observe(OUTPUT, code=1)


class Runner(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.folder = self.root / "private bundle"
        self.folder.mkdir(mode=0o700)
        self.write("Image", bytes(56) + b"ARM\x64" + bytes(8))
        self.write("lab.cpio", b"070701" + bytes(512))
        self.manifest = self.sums()
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(self.output))
        self.popen = self.enterContext(patch.object(subprocess, "Popen"))
        self.vm = self.popen.return_value.__enter__.return_value
        self.vm.poll.return_value = None
        self.observe = self.enterContext(patch.object(sim, "observe"))

    def write(self, name, data, *, folder=None):
        path = (folder or self.folder) / name
        path.write_bytes(data)
        path.chmod(0o600)

    def sums(self):
        data = b"".join(sha256((self.folder / name).read_bytes()).hexdigest().encode() + b"  "
                        + name.encode() + b"\n" for name in ("Image", "lab.cpio"))
        self.write("SHA256SUMS", data)
        return data

    def invoke(self, path=None):
        return sim.main([str(path or self.folder), "--accel", "tcg"])

    def addon(self, data=b"070701" + b"A"*506):
        folder = self.root / "private runtime"
        folder.mkdir(mode=0o700, exist_ok=True)
        self.write("android.cpio", data, folder=folder)
        self.write("SHA256SUMS", sha256(data).hexdigest().encode() + b"  android.cpio\n", folder=folder)
        return folder

    def align_base(self):
        self.write("lab.cpio", b"070701" + b"B"*1018)
        self.sums()

    def invoke_android(self, addon):
        return sim.main([str(self.folder), "--accel", "tcg", "--android-runtime", str(addon)])

    def test_voice_is_opt_in_and_never_adds_host_audio(self):
        self.align_base()
        for art in (False, True):
            args = [str(self.folder), "--voice", "--accel", "tcg"]
            options = {"voice": True}
            if art:
                args += ["--android-runtime", str(self.addon())]
                options["art"] = True
            self.assertEqual(sim.main(args), 0)
            self.observe.assert_called_with(self.vm, **options)
            expected = sim.command("tcg", art=art)
            self.assertNotIn("wlab.voice", expected[-1])
            expected[-1] += " wlab.voice=1"
            argv = self.popen.call_args.args[0]
            self.assertEqual(argv, expected)
            self.assertTrue(set(argv).isdisjoint({"-audio", "-audiodev", "-soundhw", "-usb", "-netdev"}))
            self.assertEqual(argv[argv.index("-nic")+1], "none")
            self.assertNotIn("sound", " ".join(argv))
        self.assertEqual(self.output.getvalue().splitlines(), [
            "PASS. Synthetic voice and chat over simulated Wi-Fi in QEMU.",
            "PASS. APK bridge, synthetic voice and chat over simulated Wi-Fi in QEMU. No Android UI or device.",
        ])

    def test_verified_runtime_only_appended_to_copy(self):
        self.align_base()
        addon = self.addon()
        base = self.folder / "lab.cpio"
        android = addon / "android.cpio"
        initial = base.read_bytes(), android.read_bytes()

        def inspect(vm, *, art):
            self.assertTrue(art)
            work = self.popen.call_args.kwargs["cwd"]
            self.assertEqual({p.name for p in work.iterdir()}, {"Image", "lab.cpio"})
            self.assertEqual((work / "lab.cpio").read_bytes(), b"".join(initial))
            self.assertFalse((work / "lab.cpio").samefile(base))
            self.assertEqual(stat.S_IMODE((work / "lab.cpio").stat().st_mode), 0o600)

        self.observe.side_effect = inspect
        self.assertEqual(self.invoke_android(addon), 0)
        self.observe.assert_called_once_with(self.vm, art=True)
        self.assertEqual((base.read_bytes(), android.read_bytes()), initial)
        expected = sim.command("tcg")
        self.assertNotIn("wlab.art", expected[-1])
        self.assertEqual(expected[expected.index("-m")+1], "1600M")
        expected[expected.index("-m")+1] = "4096M"
        expected[-1] += " wlab.art=1"
        self.assertEqual(self.popen.call_args.args[0], expected)
        self.assertFalse(self.popen.call_args.kwargs["cwd"].exists())
        self.assertEqual(self.output.getvalue(),
                         "PASS. APK bridge and two-way chat over simulated Wi-Fi in QEMU. No Android UI or device.\n")

    def test_android_refuses_unaligned_malformed_or_changed_archives(self):
        self.assertEqual(self.invoke_android(self.addon()), 1)  # original base is not aligned
        self.align_base()
        for bad in (b"070701"+bytes(507), b"070702"+bytes(506), b""):
            self.assertEqual(self.invoke_android(self.addon(bad)), 1)
        addon = self.addon()
        sums = (addon / "SHA256SUMS").read_bytes()
        for invalid in (sums.upper(), sums[:-1], sums.replace(b"  ", b" "), sums + sums,
                        sums.replace(b"android.cpio", b"../android.cpio")):
            self.write("SHA256SUMS", invalid, folder=addon)
            self.assertEqual(self.invoke_android(addon), 1)
        self.addon()
        self.write("android.cpio", b"070701"+bytes(506), folder=addon)
        self.assertEqual(self.invoke_android(addon), 1)
        with (addon / "android.cpio").open("wb") as archive:
            archive.truncate((128 << 20) + 512)
        self.assertEqual(self.invoke_android(addon), 1)
        self.popen.assert_not_called()

    def test_android_refuses_input_metadata_change_during_copy(self):
        self.align_base()
        addon = self.addon()
        expected = (addon / "android.cpio").stat()
        fstat, reads = os.fstat, 0

        def changed(fd):
            nonlocal reads
            details = fstat(fd)
            if os.path.samestat(expected, details):
                reads += 1
                if reads == 2:
                    return Mock(st_ctime_ns=expected.st_ctime_ns + 1)
            return details

        with patch.object(sim.os, "fstat", changed):
            self.assertEqual(self.invoke_android(addon), 1)
        self.assertEqual(reads, 2)
        self.popen.assert_not_called()

    def test_android_requires_private_canonical_directory_and_exact_files(self):
        self.align_base()
        folder = self.addon()
        alias = self.root / "linked"
        alias.symlink_to(folder)
        for bad in (folder.name, alias, folder / ".." / folder.name):
            self.assertEqual(self.invoke_android(bad), 1)
        folder.chmod(0o755)
        self.assertEqual(self.invoke_android(folder), 1)
        folder.chmod(0o700)
        self.write("extra", b"extra", folder=folder)
        self.assertEqual(self.invoke_android(folder), 1)
        (folder / "extra").unlink()
        for name in ("android.cpio", "SHA256SUMS"):
            path = folder / name
            path.chmod(0o644)
            self.assertEqual(self.invoke_android(folder), 1)
            path.chmod(0o600)
            copy = self.root / name
            copy.hardlink_to(path)
            self.assertEqual(self.invoke_android(folder), 1)
            path.unlink()
            path.symlink_to(copy)
            self.assertEqual(self.invoke_android(folder), 1)
            path.unlink()
            copy.rename(path)
        self.popen.assert_not_called()

    def test_private_copy_no_logs_or_host_interfaces(self):
        def inspect(vm):
            opts = self.popen.call_args.kwargs
            work = opts["cwd"]
            self.assertIs(vm, self.vm)
            self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
            self.assertEqual({p.name for p in work.iterdir()}, {"Image", "lab.cpio"})
            for path in work.iterdir():
                source = self.folder / path.name
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                self.assertFalse(path.samefile(source))
                self.assertEqual(path.read_bytes(), source.read_bytes())
            self.assertEqual(opts["env"], {"PATH": os.environ["PATH"], "HOME": str(work), "TMPDIR": str(work)})
            self.assertEqual((opts["stdin"], opts["stdout"], opts["stderr"]),
                             (subprocess.DEVNULL, subprocess.PIPE, subprocess.DEVNULL))

        self.observe.side_effect = inspect
        self.assertEqual(self.invoke(), 0)
        self.observe.assert_called_once()
        self.vm.terminate.assert_called_once()
        self.assertFalse(self.popen.call_args.kwargs["cwd"].exists())
        self.assertEqual(self.output.getvalue(), "PASS. Simulated Wi-Fi and two-way chat completed in QEMU.\n")

    def test_diskless_and_offline_for_all_accelerators(self):
        for accel in ("tcg", "hvf", "kvm"):
            args = sim.command(accel)
            self.assertEqual(args[0], "qemu-system-aarch64")
            self.assertTrue({"-no-user-config", "-nodefaults", "-no-reboot"} <= set(args))
            for flag, value in (("-machine", "virt,accel=" + accel), ("-cpu", "max" if accel == "tcg" else "host"),
                                ("-nic", "none"), ("-monitor", "none"), ("-display", "none"), ("-serial", "stdio"),
                                ("-device", "virtio-rng-pci,rng=rng0"), ("-kernel", "Image"), ("-initrd", "lab.cpio")):
                self.assertEqual([args[i+1] for i, item in enumerate(args) if item == flag], [value])
            self.assertTrue(set(args).isdisjoint({"-netdev", "-drive", "-qmp", "-usb", "-virtfs", "-blockdev"}))
            self.assertIn("wlab.virtual=1", args[-1])
            self.assertIn("systemd.unit=wlab.target", args[-1])

    def test_reject_manifest_variations_and_changed_payload(self):
        sums = self.manifest
        for invalid in (sums.upper(), sums[:-1], sums.replace(b"  ", b" "), sums + sums, sums.replace(b"\n", b"\r\n"),
                        b"".join(reversed(sums.splitlines(True))), sums.replace(b"Image", b"../Image")):
            self.write("SHA256SUMS", invalid)
            self.assertEqual(self.invoke(), 1)
        self.write("SHA256SUMS", sums)
        self.write("lab.cpio", b"070701" + bytes(513))
        self.assertEqual(self.invoke(), 1)
        self.write("lab.cpio", b"wrong format")
        self.sums()
        self.assertEqual(self.invoke(), 1)
        self.popen.assert_not_called()

    def test_reject_path_aliases_permissions_links_and_extra_files(self):
        self.assertEqual(self.invoke(self.folder / ".." / self.folder.name), 1)
        alias = self.root / "alias"
        alias.symlink_to(self.folder)
        self.assertEqual(self.invoke(alias), 1)
        self.folder.chmod(0o755)
        self.assertEqual(self.invoke(), 1)
        self.folder.chmod(0o700)
        self.write("console", b"extra")
        self.assertEqual(self.invoke(), 1)
        (self.folder / "console").unlink()
        image = self.folder / "Image"
        image.chmod(0o644)
        self.assertEqual(self.invoke(), 1)
        image.chmod(0o600)
        (self.root / "link").hardlink_to(image)
        self.assertEqual(self.invoke(), 1)
        image.unlink()
        image.symlink_to(self.root / "link")
        self.assertEqual(self.invoke(), 1)
        self.popen.assert_not_called()

    def test_reject_wrong_owner_nonregular_or_oversized_input(self):
        with patch.object(sim.os, "getuid", return_value=os.getuid()+1):
            self.assertEqual(self.invoke(), 1)
        image = self.folder / "Image"
        with image.open("wb") as asset:
            asset.truncate(sim.LIMITS["Image"]+1)
        self.assertEqual(self.invoke(), 1)
        image.unlink()
        os.mkfifo(image, mode=0o600)
        self.assertEqual(self.invoke(), 1)
        self.popen.assert_not_called()

    def test_cleanup_and_fixed_failure(self):
        self.observe.side_effect = KeyboardInterrupt("sensitive output")
        self.assertEqual(self.invoke(), 1)
        self.vm.terminate.assert_called_once()
        self.assertFalse(self.popen.call_args.kwargs["cwd"].exists())
        self.assertEqual(self.output.getvalue(), sim.FAIL + "\n")
