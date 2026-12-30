# SPDX-License-Identifier: GPL-2.0-only
"""Inside the disposable virt guest only. No physical interface is a test target."""
from contextlib import ExitStack
import os
from pathlib import Path
import secrets
import socket
import subprocess
import time


ROOT = Path("/opt/wlab")
LIB = ROOT / "lib"
BUSY = ROOT / "bin/busybox"
KEY = Path("/run/fixture.key")
CONFIG = Path("/run/hostapd.conf")
PEER = Path("/run/wlab-peer")
IP = "/usr/bin/ip"


def require(ok):
    if not ok:
        raise ValueError("Simulation precondition failed")


def status(marker):
    print("WL: " + marker, flush=True)


def run(args, timeout=8):
    return subprocess.run(args, check=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=timeout).stdout


def stop(child):
    if child.poll() is None:
        child.terminate()
    try:
        child.wait(timeout=2)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def start(stack, args):
    child = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
    stack.callback(stop, child)
    return child


def tool(name, *args):
    # Keep Debian test utilities separate from the Manjaro dynamic loader.
    return [LIB / "ld-linux-aarch64.so.1", "--inhibit-cache", "--library-path", LIB,
            ROOT / "bin" / name, *args]


def check_board(root=Path("/")):
    require(os.getuid() == os.geteuid() == 0)
    require((root / "proc/device-tree/compatible").read_bytes() == b"linux,dummy-virt\0")
    args = (root / "proc/cmdline").read_text().split()
    for flag in ("wlab.virtual=1", "systemd.unit=wlab.target", "net.ifnames=0"):
        require(args.count(flag) == 1)
    require((root / "etc/akita-compact-mode").read_bytes() == b"akita\n")
    require(sorted(name for _, name in socket.if_nameindex()) ==
            ["hwsim0", "lo", "wlan0", "wlp1s0"])
    radios = root / "sys/class/ieee80211"
    require(sorted(p.name for p in radios.iterdir()) == ["phy0", "phy1"])
    for phy in radios.iterdir():
        require(phy.resolve(strict=True).is_relative_to(root / "sys/devices/virtual/mac80211_hwsim"))
    require((root / "sys/module/mac80211_hwsim").is_dir())
    require((root / "proc/1/comm").read_bytes() == b"systemd\n")
    require(run(["/usr/bin/nmcli", "--version"]).strip().endswith(b"1.46.0-2"))
    require(not run([IP, "route", "show", "default"]).strip())


def isolate_ap(stack):
    namespace = start(stack, [BUSY, "unshare", "-n", BUSY, "sleep", "180"])
    net = [BUSY, "nsenter", "-t", str(namespace.pid), "-n", "--"]
    base = os.stat("/proc/self/ns/net").st_ino
    path = f"/proc/{namespace.pid}/ns/net"
    for _ in range(40):
        if os.stat(path).st_ino != base:
            break
        time.sleep(.05)
    require(os.stat(path).st_ino != base and namespace.poll() is None)
    run(tool("iw", "phy", "phy0", "set", "netns", str(namespace.pid)))
    run(net + [IP, "link", "set", "lo", "up"])
    run(net + [IP, "link", "set", "wlan0", "name", "ap0"])
    run(net + [IP, "addr", "add", "10.77.8.1/24", "dev", "ap0"])
    require(not run(net + [IP, "route", "show", "default"]).strip())
    return net


def private_text(stack, path, contents):
    with path.open("x") as out:
        stack.callback(path.unlink, missing_ok=True)
        out.write(contents)
    path.chmod(0o400)


def access_point(stack, net):
    key = secrets.token_hex(16)
    private_text(stack, KEY, key)
    os.chown(KEY, 1000, 1000)
    private_text(stack, CONFIG, "interface=ap0\ndriver=nl80211\nssid=MobileLab\nhw_mode=g\n"
                 "channel=1\nwpa=2\nwpa_key_mgmt=WPA-PSK\nrsn_pairwise=CCMP\nwpa_passphrase="
                 + key + "\n")
    ap = start(stack, net + tool("hostapd", CONFIG))
    for _ in range(35):
        require(ap.poll() is None)
        if b"type AP" in run(net + tool("iw", "dev", "ap0", "info")):
            break
        time.sleep(.1)
    else:
        raise TimeoutError
    status("WPA2_AP")
    # Only a local DNS answer. Option 3 without a value suppresses the gateway.
    server = start(stack, net + tool(
        "dnsmasq", "--keep-in-foreground", "--conf-file=/dev/null", "--user=nobody",
        "--group=nobody", "--interface=ap0", "--bind-interfaces", "--no-hosts", "--no-resolv",
        "--address=/chat.test/10.77.8.1", "--dhcp-range=10.77.8.20,10.77.8.30,255.255.255.0,5m",
        "--dhcp-option=3", "--dhcp-option=6,10.77.8.1", "--dhcp-leasefile=/run/wlab.leases"))
    time.sleep(.3)
    require(server.poll() is None and ap.poll() is None)
    status("DHCP_AND_DNS_SERVER")


def station():
    run(["systemctl", "start", "wlab-supplicant.service"], 16)
    status("SUPPLICANT")
    run(["systemctl", "start", "wlab-nm.service"], 24)
    for _ in range(36):
        state = run(["nmcli", "-g", "GENERAL.STATE", "device", "show", "wlp1s0"])
        if state.split()[:1] == [b"30"]:
            status("NETWORKMANAGER")
            return
        time.sleep(.3)
    raise TimeoutError


def test(stack):
    check_board()
    status("SYSTEMD")
    net = isolate_ap(stack)
    access_point(stack, net)
    station()
    PEER.mkdir(mode=0o700)
    os.chown(PEER, 1000, 1000)
    if "wlab.art=1" in Path("/proc/cmdline").read_text().split():
        # Both peers use this directory for a single control socket. The
        # Android process will be rooted in its own read-only filesystem.
        runtime = ROOT / "android"
        require(runtime.is_mount())
        run([BUSY, "mount", "-o", "bind", PEER, runtime / "run/wlab-peer"])
    remote = start(stack, net + ["/usr/bin/python3", "-IB", ROOT / "peer.py"])
    for _ in range(50):
        if (PEER / "fixture.sock").is_socket():
            break
        time.sleep(.07)
    require((PEER / "fixture.sock").is_socket() and remote.poll() is None)
    status("AP_PEER")
    run(["systemctl", "start", "wlab-seat.service"], 130)
    require(remote.wait(timeout=4) == 0)
    require(run(["systemctl", "show", "wlab-seat.service", "-p", "Result",
                 "--value"]).strip() == b"success")
    run(["systemctl", "stop", "wlab-nm.service", "wlab-supplicant.service"], 20)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        with ExitStack() as stack:
            test(stack)
    except Exception:
        status("END FAIL")
        raise SystemExit(1)
    status("END OK")
