# SPDX-License-Identifier: GPL-2.0-only
"""Run only through test-bearer.sh in an unprivileged disposable Linux namespace."""

from contextlib import ExitStack, contextmanager
import errno
from hashlib import sha256
import json
import os
from pathlib import Path
import socket
import struct
import subprocess as sp
import sys
import tempfile
import time

CLIENT, SERVER = "10.90.0.1", "10.90.0.2"
VOIP = Path(__file__).resolve().parents[2] / "voip/scripts"
PIN = {
    "data_network.py": "2edc524d47a333f4d5ef7181fc36f183511d060675bb4aa02de6a1b417f57c0f",
    "paths.py": "81cb070e726d3235df58ad2963e5a88636f6a17ca93b9f52d5c01bc346914b88",
    "cp.py": "9b6fc57c73cb20cc20a15f3f25918abf2254d4ddd9c511c8ee1ee9c630318511",
    "data_call.py": "fbe912d0f438aa02029f8b37b22fd0faa8dc896e889fa6c8b6e9b438f965a713",
    "sit_names.py": "c08878d55e00e19fe165a38f9b7ea7044f7e5acbd069264a41d218380dcf5590",
}


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def run(*args):
    return sp.check_output(args, text=True, timeout=10)


def ip(*args):
    return json.loads(run("ip", "-j", *args))


def load_helper(src, work):
    # Import only verified source bytes in a fresh directory, never checkout bytecode.
    lib = work / "lib"
    lib.mkdir()
    for filename, digest in PIN.items():
        data = (src / filename).read_bytes()
        require(sha256(data).hexdigest() == digest, f"Unexpected SIT source: {filename}")
        (lib / filename).write_bytes(data)
    os.environ.update(
        HOME=str(work),
        TMPDIR=str(work),
        OMAMOBILE_SIT_RUN=str(work / "state"),
        OMAMOBILE_SIT_BOOT="none",
        OMAMOBILE_SIT_DEVICE="unix:absent",
        OMAMOBILE_SIT_ROUTER="unix:absent",
    )
    sys.path.insert(0, str(lib))
    import data_network

    require(data_network.INTERFACE == work / "state/data-interface", "unexpected SIT path")
    return data_network


@contextmanager
def peer():
    with open("/proc/self/ns/net", "rb") as original, open("/run/netns/peer", "rb") as other:
        os.setns(other.fileno(), os.CLONE_NEWNET)
        try:
            yield
        finally:
            os.setns(original.fileno(), os.CLONE_NEWNET)


def lookup(resolver_path):
    # The socket retains its original network namespace after returning to the client.
    nameservers = [
        line.split()[1]
        for line in resolver_path.read_text().splitlines()
        if line.startswith("nameserver ")
    ]
    require(nameservers == [SERVER], "unexpected resolver")
    question = b"\x03bob\x05akita\x04test\0" + struct.pack("!HH", 1, 1)
    query = struct.pack("!6H", 123, 0x0100, 1, 0, 0, 0) + question
    answer = (
        struct.pack("!6H", 123, 0x8180, 1, 1, 0, 0)
        + question
        + struct.pack("!HHHIH", 0xC00C, 1, 1, 10, 4)
        + socket.inet_aton(SERVER)
    )
    with peer():
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    with server, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        server.settimeout(2)
        client.settimeout(2)
        server.bind((SERVER, 53))
        client.connect((nameservers[0], 53))
        client.send(query)
        message, origin = server.recvfrom(512)
        require(message == query and origin[0] == CLIENT, "wrong DNS query or source")
        server.sendto(answer, origin)
        reply = client.recv(512)
        require(reply == answer, "invalid synthetic DNS reply")
        return socket.inet_ntoa(reply[-4:])


def start_call(stack, work, name, address, port, target=None):
    profile = work / name
    dump = profile / "dump"
    dump.mkdir(parents=True)
    source = profile / "voice.wav"
    run("sox", "-v", "0.70", work / f"stimuli/{name}-synthetic.wav", "-r", "48000", source)
    (profile / "accounts").write_text(f"<sip:{name}@{address}:{port}>;regint=0;answermode=auto\n")
    (profile / "config").write_text(f"""module_path /usr/lib/baresip/modules
module uuid.so
module aufile.so
module sndfile.so
module opus.so
module_app account.so
module_app menu.so
dns_server {SERVER}:53
sip_listen {address}:{port}
audio_player aufile,{dump}/render.wav
audio_source aufile,{source}
audio_alert aufile,{dump}/alert.wav
audio_srate 48000
audio_channels 1
audio_level no
rtcp_enable yes
snd_path {dump}
opus_bitrate 16000
opus_application voip
opus_complexity 8
opus_cbr yes
opus_stereo no
opus_sprop_stereo no
""")
    argv = ["baresip", "-s", "-n", address, "-t", "13", "-f", profile]
    if target:
        require(target == SERVER, "invalid peer")
        argv.extend(["-e", f"/dial sip:bob@{target}:5062"])
    log = stack.enter_context((work / f"{name}.log").open("w"))
    proc = stack.enter_context(sp.Popen(argv, stdout=log, stderr=sp.STDOUT, stdin=sp.DEVNULL))
    stack.callback(lambda: proc.kill() if proc.poll() is None else None)
    return proc


def opus(work, dev, target):
    require(
        run(sys.executable, "-IB", VOIP / "make-stimuli.py", work / "stimuli").strip() == "yes",
        "synthetic speech required",
    )
    for ns, link in [([], dev), (["-n", "peer"], "uplink")]:
        run(
            "tc",
            *ns,
            "qdisc",
            "add",
            "dev",
            link,
            "root",
            "tbf",
            "rate",
            "48kbit",
            "burst",
            "12kb",
            "latency",
            "200ms",
        )
    started = time.monotonic()
    with ExitStack() as stack:
        with peer():
            bob = start_call(stack, work, "bob", SERVER, 5062)
        time.sleep(1)
        alice = start_call(stack, work, "alice", CLIENT, 5060, target)
        require(alice.wait(timeout=20) == bob.wait(timeout=5) == 0, "Baresip failed")
    (work / "elapsed-seconds.txt").write_text(str(round(time.monotonic() - started)))
    for name, ns, link in [("alice", [], dev), ("bob", ["-n", "peer"], "uplink")]:
        stats = run("tc", *ns, "-s", "qdisc", "show", "dev", link)
        (work / f"{name}-qdisc.txt").write_text(stats)
    result = sp.run(
        [sys.executable, "-IB", VOIP / "validate-codec-bandwidth.py", work, "opus"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    print(result.stdout)
    if result.stderr:
        print(result.stderr, file=sys.stderr)
    result.check_returncode()
    metrics = json.loads(result.stdout)
    for name in ("alice", "bob"):
        rates = metrics["endpoints"][name]["baresip_audio_rate_log_bps"]
        require(rates and min(rates) > 0, f"no bidirectional audio at {name}")
        require(metrics["tbf_egress"][name]["sent_packets"] > 100, "too few media packets")


def test(helper, work):
    # Both ends of every link are confined to the two disposable namespaces.
    run("ip", "netns", "add", "peer")
    run("ip", "link", "set", "lo", "up")
    run("ip", "link", "add", "rmnet0", "type", "veth", "peer", "name", "sink")
    run("ip", "link", "set", "sink", "up")
    run("ip", "link", "add", "rmnet1", "type", "veth", "peer", "name", "uplink", "netns", "peer")
    with peer():
        run("ip", "link", "set", "lo", "up")
        run("ip", "link", "set", "uplink", "up")
        require(not ip("-4", "route"), "unexpected peer route")

    data = bytearray(132)
    struct.pack_into("<HBBB4s", data, 0, 0, 1, 2, 1, socket.inet_aton(CLIENT))
    data[0x1A:0x1E] = socket.inet_aton(SERVER)
    address, servers = helper.configuration(bytes(data))
    require((address, servers) == (CLIENT, [SERVER]), "invalid synthetic bearer")
    attempts = []

    def probe(dev):
        require(helper.INTERFACE.read_text().strip() == dev, "missing ownership record")
        p = sp.run(
            ["ping", "-n", "-q", "-c", "1", "-W", "1", "-I", dev, SERVER],
            timeout=4,
            capture_output=True,
        )
        require(p.returncode in (0, 1), "ping execution failed")
        attempts.append((dev, p.returncode == 0))
        return p.returncode == 0

    def check_clean():
        require(not ip("-4", "route") and not helper.INTERFACE.exists(), "route or record remains")
        require(helper.unused("rmnet0") and helper.unused("rmnet1"), "candidate still configured")
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            require(sock.connect_ex((SERVER, 53)) == errno.ENETUNREACH, "unexpected fallback route")

    try:
        helper.find_device(address, data[2], probe=probe)
    except RuntimeError as exc:
        require("No rmnet device" in str(exc), str(exc))
    else:
        raise RuntimeError("silent peer falsely accepted")
    require(attempts == [("rmnet0", False), ("rmnet1", False)], "wrong negative probes")
    check_clean()
    print("Silent links rejected and rolled back", attempts)
    attempts.clear()
    with peer():
        run("ip", "addr", "add", SERVER + "/30", "dev", "uplink")
        require(not ip("-4", "route", "show", "default"), "peer must have no default")

    dev = helper.find_device(address, data[2], probe=probe)
    require(attempts == [("rmnet0", False), ("rmnet1", True)] and dev == "rmnet1", attempts)
    require(helper.unused("rmnet0"), "first candidate leaked configuration")
    defaults = ip("-4", "route")
    require(
        len(defaults) == 1
        and defaults[0]["dst"] == "default"
        and defaults[0]["dev"] == dev
        and defaults[0]["metric"] == 700,
        defaults,
    )
    info = ip("-4", "address", "show", "dev", dev)[0]["addr_info"]
    require([(i["local"], i["prefixlen"]) for i in info] == [(CLIENT, 32)], info)
    route = ip("-4", "route", "get", SERVER)[0]
    require(route["dev"] == dev and route["prefsrc"] == CLIENT, route)
    print("Private synthetic route", attempts, defaults, route)

    path = work / "resolver-fixture"
    path.write_text("# original fixture\n")
    resolver = helper.Resolver(path)
    resolver.update(True, servers)
    try:
        target = lookup(path)
        print("Private DNS A bob.akita.test", target)
        opus(work, dev, target)
    finally:
        resolver.restore()
        helper.clear_stale()
    require(path.read_text() == "# original fixture\n", "resolver fixture not restored")
    check_clean()
    print("PASS simulated bearer only. Cleanup verified, private peer unreachable.")


if __name__ == "__main__":
    require(
        os.getpid() == 1 and os.getuid() == 0 and len(os.sched_getaffinity(0)) == 1,
        "use test-bearer.sh",
    )
    mapping = Path("/proc/self/uid_map").read_text().split()
    require(
        len(mapping) == 3 and mapping[0] == "0" and int(mapping[1]) > 0 and mapping[2] == "1",
        "expected isolated user namespace",
    )
    require([d["ifname"] for d in ip("link")] == ["lo"], "unexpected initial interface")
    run("mount", "-t", "tmpfs", "-o", "size=1M", "tmpfs", "/run")
    with tempfile.TemporaryDirectory(prefix="bearer-", dir=Path.cwd()) as tmp:
        work = Path(tmp).resolve()
        test(load_helper(Path(sys.argv[1]), work), work)
