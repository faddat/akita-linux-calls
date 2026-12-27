#!/usr/bin/env python3
"""SIM-free integration of the readiness probe with MMD, SITD and sit-sim.

Run only inside run-private.sh on the disposable Debian ARM64 builder. The
network and proc/sys roots are empty synthetic fixtures; mmcli is the actual
Debian binary extracted into this private test tree.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


SIMULATION = Path(__file__).resolve().parent
CELLULAR = SIMULATION.parent
MMD_ROOT = CELLULAR / "packages/omamobile-mmd"
SIT_ROOT = CELLULAR / "packages/omamobile-modem-sit"
SIMULATOR = CELLULAR / "tools/sit-sim"
MMCLI = SIMULATION / "mmcli-root/usr/bin/mmcli"
MMCLI_LIB = SIMULATION / "mmcli-root/usr/lib/aarch64-linux-gnu"
TMP_ROOT = SIMULATION / "tmp"

sys.path.insert(0, str(MMD_ROOT / "test"))
import env as mmd_test_env  # noqa: E402
import mm_api  # noqa: E402

sys.path.insert(0, str(SIMULATION))
import readiness  # noqa: E402


def wait_for(predicate, timeout: float, what: str):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = predicate()
        except mmd_test_env.GLib.Error:
            result = None
        if result:
            return result
        time.sleep(0.05)
    raise RuntimeError(f"timed out waiting for {what}")


def main() -> int:
    for path in (SIMULATOR, SIT_ROOT / "bin/omamobile-sitd", MMD_ROOT / "bin/omamobile-mmd", MMCLI):
        if not path.is_file():
            raise RuntimeError(f"missing required private test input: {path}")
    if not TMP_ROOT.is_dir():
        raise RuntimeError("private simulation tmp directory is missing")
    if not os.environ.get("MMD_PRIVATE_DBUS_HIDDEN") == "1":
        raise RuntimeError("run-private.sh must hide the host system bus socket first")
    if Path("/run/dbus/system_bus_socket").exists():
        raise RuntimeError("host system D-Bus socket is visible in the test namespace")

    work = Path(tempfile.mkdtemp(prefix="mmd-readiness-", dir=TMP_ROOT))
    run = work / "run"
    run.mkdir(mode=0o700)
    (work / "sit.conf").write_text(
        "[network]\napn = internet.example\nip_type = ipv4v6\n"
        "sim_timeout = 20\nregister_timeout = 30\n[audio]\ncard = none\n"
    )
    log_files = []
    processes: list[subprocess.Popen] = []
    bus = None
    mmd = None
    old_cwd = Path.cwd()
    try:
        os.chdir(work)
        for name in ("sim.log", "sitd.log"):
            log_files.append(open(work / name, "w", encoding="utf-8"))
        python = sys.executable
        processes.append(subprocess.Popen(
            [python, str(SIMULATOR), "--ipc", "ipc0", "--router", "router",
             "--transcript", "transcript.jsonl", "--control", "control"],
            cwd=work, stdout=log_files[0], stderr=subprocess.STDOUT,
        ))
        wait_for(lambda: (work / "router").exists(), 5, "simulator IPC router")
        sit_env = {
            "PATH": "/usr/bin:/bin",
            "HOME": str(work),
            "LC_ALL": "C",
            "PYTHONDONTWRITEBYTECODE": "1",
            "OMAMOBILE_SIT_RUN": "run",
            "OMAMOBILE_SIT_STATE": "state",
            "OMAMOBILE_SIT_CONFIG": "sit.conf",
            "OMAMOBILE_SIT_DEVICE": "unix:ipc0",
            "OMAMOBILE_SIT_ROUTER": "unix:router",
            "OMAMOBILE_SIT_BOOT": "none",
        }
        processes.append(subprocess.Popen(
            [python, str(SIT_ROOT / "bin/omamobile-sitd"), "--bringup"],
            cwd=work, env=sit_env, stdout=log_files[1], stderr=subprocess.STDOUT,
        ))
        wait_for(lambda: (run / "socket").exists(), 40, "simulated SIT daemon socket")

        bus = mmd_test_env.PrivateBus(str(work))
        bus.address = "unix:path=" + str(work / "bus")
        bus_env = dict(os.environ)
        bus_env.pop("DBUS_SESSION_BUS_ADDRESS", None)
        bus_env["DBUS_SYSTEM_BUS_ADDRESS"] = bus.address
        bus_env["PYTHONDONTWRITEBYTECODE"] = "1"
        os.environ.clear()
        os.environ.update(bus_env)
        mmd = mmd_test_env.Mmd(bus, "run/socket", str(work))
        client = mmd_test_env.Client(bus.connection)
        objects = wait_for(lambda: client.objects(), 10, "MMD modem object")
        modem_path = next(path for path, interfaces in objects.items() if mm_api.MODEM in interfaces)
        modem_props = wait_for(
            lambda: (props if (props := client.props(modem_path, mm_api.MODEM)).get("State")
                     == mm_api.STATE_CONNECTED else None),
            45,
            "simulated MMD data connection",
        )
        access = modem_props.get("AccessTechnologies", 0)
        if not isinstance(access, int) or not access & mm_api.ACCESS["LTE"]:
            raise RuntimeError("MMD did not report the simulator's LTE access technology")

        # mmcli is the actual Debian binary. Its system-bus address is the
        # absolute private test socket; /run/dbus is hidden by run-private.sh.
        test_env = {
            "PATH": f"{SIMULATION / 'bin'}:{MMCLI.parent}:/usr/bin:/bin",
            "HOME": str(work),
            "LC_ALL": "C",
            "DBUS_SYSTEM_BUS_ADDRESS": bus.address,
            "LD_LIBRARY_PATH": str(MMCLI_LIB),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        mmcli_version = subprocess.run(
            [str(MMCLI), "--version"], cwd=work, env=test_env,
            text=True, capture_output=True, timeout=8, check=False,
        )
        if mmcli_version.returncode or "1.24.0" not in mmcli_version.stdout + mmcli_version.stderr:
            raise RuntimeError("extracted Debian mmcli version check failed")
        listed = subprocess.run(
            [str(MMCLI), "--list-modems"], cwd=work, env=test_env,
            text=True, capture_output=True, timeout=8, check=False,
        )
        match = re.search(r"/org/freedesktop/ModemManager1/Modem/[0-9]+", listed.stdout)
        if listed.returncode or not match:
            raise RuntimeError("actual mmcli did not see the private MMD modem object")
        direct = subprocess.run(
            [str(MMCLI), f"--modem={match.group(0)}", "--output-keyvalue"],
            cwd=work, env=test_env, text=True, capture_output=True, timeout=8, check=False,
        )
        if direct.returncode:
            raise RuntimeError("actual mmcli could not read the private MMD modem object")

        # No NetworkManager client or public network state: the shim fails
        # closed, while the probe receives empty isolated sysfs/procfs roots.
        bindir = work / "bin"
        bindir.mkdir(mode=0o700)
        nmcli = bindir / "nmcli"
        nmcli.write_text("#!/bin/sh\nexit 1\n")
        nmcli.chmod(0o700)
        sys_root = work / "sys"
        proc_root = work / "proc"
        (sys_root / "bus/pci/devices").mkdir(parents=True)
        (sys_root / "class/net").mkdir(parents=True)
        (proc_root / "net").mkdir(parents=True)
        (proc_root / "net/route").write_text(
            "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
        )
        test_env["PATH"] = f"{bindir}:{MMCLI.parent}:/usr/bin:/bin"
        previous_env = dict(os.environ)
        previous_argv = sys.argv
        try:
            os.environ.clear()
            os.environ.update(test_env)
            sys.argv = ["readiness.py", "--sys-root", str(sys_root), "--proc-root", str(proc_root)]
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                readiness.main()
        finally:
            os.environ.clear()
            os.environ.update(previous_env)
            sys.argv = previous_argv

        report = output.getvalue()
        if "state=connected" not in report:
            raise RuntimeError("readiness did not expose MMD's connected state")
        for forbidden in ("00101", "Test Network", "internet.example", "55501"):
            if forbidden in report:
                raise RuntimeError("readiness output included a synthetic identifier")

        direct_fields = {}
        direct_access = []
        technology_keys = set()
        for line in direct.stdout.splitlines():
            key, sep, value = line.partition(":")
            key = key.strip()
            if "access-techno" in key.lower() or "technology" in key.lower():
                technology_keys.add(key)
            field = readiness.SAFE_MODEM_FIELDS.get(key)
            if field is None and readiness.INDEXED_ACCESS_FIELD.fullmatch(key):
                field = "access"
            if sep and field == "access":
                direct_access.extend(
                    item for item in re.findall(r"[a-z0-9_-]+", value.lower())
                    if item in readiness.SAFE_ACCESS_TECHNOLOGIES
                )
            elif sep and field is not None:
                direct_fields[field] = value.strip().lower()
        if direct_access:
            direct_fields["access"] = ",".join(dict.fromkeys(direct_access))
        modem_line = next((line for line in report.splitlines() if line.startswith("  modem ")), "")
        probe_fields = dict(re.findall(r"\b(state|access|signal)=([a-z0-9+_-]+)", modem_line))

        def printable(field):
            return direct_fields.get(field, "unavailable").replace(" ", "_")

        def probe_value(field):
            return probe_fields.get(field, "unavailable")

        if "modem.generic.access-technologies.value[1]" not in technology_keys:
            raise RuntimeError("mmcli did not use the observed indexed technology key")
        if direct_fields.get("state") != "connected" or direct_fields.get("access") != "lte":
            raise RuntimeError("actual mmcli state/access fields did not match the private MMD bus")
        if direct_fields.get("signal") != "0":
            raise RuntimeError("simulator signal field changed from the expected zero fixture")
        if probe_value("state") != "connected" or probe_value("access") != "lte":
            raise RuntimeError("readiness did not expose the indexed LTE technology field")
        if ("rmnet: no rmnet interfaces" not in report or
                "IPv4 default route: none on rmnet" not in report or
                "NetworkManager: query unavailable" not in report):
            raise RuntimeError("synthetic interface/route or fail-closed NetworkManager fixture changed")

        print("simulator_to_MMD=connected; MMD_access=LTE")
        print("actual_mmcli=1.24.0; private_DBus_modem_query=PASS")
        print(f"mmcli_state={printable('state')}; probe_state={probe_value('state')}")
        print(f"mmcli_access={printable('access')}; probe_access={probe_value('access')}")
        print(f"mmcli_signal={printable('signal')}; probe_signal={probe_value('signal')}")
        print("mmcli_access_technology_keys=" + (",".join(sorted(technology_keys)) if technology_keys else "none"))
        print("readiness_route=none; NetworkManager=unavailable (isolated shim)")
        print("synthetic_sysfs=empty; no live interface, route, host bus, or network queried")
        return 0
    finally:
        if mmd is not None:
            mmd.stop()
        if bus is not None:
            bus.close()
        for proc in reversed(processes):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(8)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        for log_file in log_files:
            log_file.close()
        os.chdir(old_cwd)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
