#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run two synthetic Iroh calls between macOS and a verified Akita RAM boot."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import re
import resource
import shlex
import stat
import struct
import sys
import tempfile
import wave

HERE = Path(__file__).resolve().parent
VOICE = HERE.parent / "client/voice.py"
PEER = HERE / "peer.py"
sys.path.insert(0, str(HERE.parents[1] / "native"))
import board  # noqa: E402

NAMES = ("Pixel 8a", "Mac")
MARKERS = ((697, 1209), (770, 1336))
RATE = 8000
NBYTES = RATE * 10 * 2
PHONE_HELPER = "/usr/local/bin/akita-iroh"
PHONE_CODEC = "/usr/local/lib/akita/iroh/voice.py"


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def private_sample(path: Path, index: int) -> bytes:
    """Check the generator's WAV format, marker pair, gap and tone-only fallback."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        st = os.fstat(fd)
        check(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid()
              and st.st_nlink == 1 and not st.st_mode & 0o077 and st.st_size <= 400_000,
              "Use a fresh private sample file")
        with wave.open(stream, "rb") as wav:
            check((wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes())
                  == (1, 2, RATE, RATE * 20), "Unexpected WAV format")
            data = wav.readframes(RATE * 20)
    check(len(data) == 2 * NBYTES, "Incomplete sample")
    a, b = MARKERS[index]
    for n, (actual,) in enumerate(struct.iter_unpack("<h", data[:4 * RATE])):
        expected = int(2600 * math.sin(2 * math.pi * a * n / RATE)
                       + 2600 * math.sin(2 * math.pi * b * n / RATE))
        check(abs(actual - expected) <= 1, "Incorrect synthetic call marker")
    start = 4 * RATE + RATE // 5
    check(not any(data[4 * RATE:start]), "Missing marker gap")
    voice = data[start:start + 4 * RATE]
    check(any(voice) and voice != data[:4 * RATE], "Speech unavailable. Regenerate with espeak-ng")
    return data[:NBYTES]


def line_record(line: bytes, phase: str) -> dict:
    def unique(pairs):
        result = dict(pairs)
        check(len(result) == len(pairs), "Duplicate field")
        return result

    check(0 < len(line) <= 256 * 1024 and line.endswith(b"\n"), "Invalid response size")
    obj = json.loads(line, object_pairs_hook=unique)
    check(isinstance(obj, dict) and obj.get("phase") == phase, "Unexpected endpoint state")
    fields = {
        "public": {"identity"}, "ready": set(), "active": {"dial"},
        "closed": {"dial", "got", "count", "codec", "peak_gap_ms", "seconds", "pcm"},
    }
    check(set(obj) == fields[phase] | {"phase"}, "Unexpected event fields")
    return obj


def metric(value, low, high):
    return type(value) in (float, int) and math.isfinite(value) and low <= value <= high


def unpack_result(item: dict, dial: bool) -> bytes:
    check(item["dial"] is dial and item["codec"] == "opus" and type(item["count"]) is int
          and item["count"] == 500 and type(item["got"]) is int and 2 <= item["got"] <= 500,
          "Unexpected media record")
    check(metric(item["seconds"], 0, 25) and metric(item["peak_gap_ms"], 0, 25000),
          "Invalid media timing")
    encoded = item.pop("pcm")
    check(isinstance(encoded, str) and len(encoded) == ((NBYTES + 2) // 3 * 4), "Bad PCM field")
    pcm = base64.b64decode(encoded, validate=True)
    check(len(pcm) == NBYTES, "Bad PCM length")
    return pcm


def score(reference, received):
    import numpy as np
    from scipy.signal import correlate, correlation_lags
    from pystoi import stoi

    check(len(reference) == len(received) == NBYTES, "Incorrect test duration")
    # Exclude the DTMF marker. Accept up to 30 ms codec alignment adjustment.
    start, end = 17600, 61800
    ref = np.frombuffer(reference, dtype="<i2").astype("float64")[start:end]
    samples = np.frombuffer(received, dtype="<i2").astype("float64")
    check(np.std(ref) > 100 and np.std(samples) > 100, "Insufficient signal")
    lag = int(correlation_lags(len(samples), len(ref))[np.argmax(correlate(samples, ref, method="fft"))])
    check(abs(lag - start) <= 240, "Audio alignment failed")
    aligned = samples[lag:lag + len(ref)]
    check(np.std(aligned) > 100, "Missing speech interval")
    corr = float(np.corrcoef(ref, aligned)[0, 1])
    intelligibility = float(stoi(ref, aligned, RATE))
    check(math.isfinite(corr) and math.isfinite(intelligibility), "Invalid speech score")
    return corr, intelligibility


def phone_command(release: str, probe: str, voice_digest: str) -> str:
    check(board.matches_release("akita", release) and re.fullmatch("[a-zA-Z0-9._+-]+", release),
          "Mismatched release")
    check(re.fullmatch("[a-f0-9]{64}", voice_digest), "Bad voice digest")
    # Run only on the identity-pinned systemd endpoint. Keep the root shell out
    # of the audio session and require the original immutable application files.
    return board.REPORT + f"""
test "$(uname -r)" = {shlex.quote(release)}
test "$(id -u handset)" = 1000
test "$(id -u)" = 0
for app in {PHONE_HELPER} {PHONE_CODEC}; do
    test -f "$app"
    test -f "/run/akita/lower$app"
    original=$(sha256sum <"/run/akita/lower$app")
    current=$(sha256sum <"$app")
    test "$current" = "$original"
done
echo '{voice_digest}  {PHONE_CODEC}' | sha256sum -c --status -
exec timeout 95 runuser -u handset -- /usr/bin/python3 -I -B -u -c {shlex.quote(probe)} \\
    --helper {PHONE_HELPER} --voice {PHONE_CODEC} --first dial
"""


def link(interface):
    return board.require_link(interface, "akita", mac_auto_link_local=True, mac_usb_ncm=True)


async def phase(procs, name):
    async def read(proc):
        return line_record(await asyncio.wait_for(proc.stdout.readline(), 29), name)
    return await asyncio.gather(*(read(p) for p in procs))


async def send(procs, lines):
    for proc, line in zip(procs, lines, strict=True):
        proc.stdin.write(line + b"\n")
    await asyncio.wait_for(asyncio.gather(*(p.stdin.drain() for p in procs)), 5)


async def stop(proc):
    if proc.returncode is None:
        proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), 4)
        except asyncio.TimeoutError:
            proc.kill()
            await asyncio.wait_for(proc.wait(), 4)


async def test_calls(args):
    check(sys.platform == "darwin" and os.geteuid() != 0, "Use an unprivileged macOS account")
    check(args.helper.is_absolute(), "Use the absolute path to a trusted native helper")
    samples = [private_sample(args.samples / f"{name}-synthetic.wav", i)
               for i, name in enumerate(("alice", "bob"))]
    folder = args.board.resolve(strict=True)
    info = board.verify_board(folder, device="akita")
    source = link(args.interface)
    addresses = (board.REMOTE, source)
    check(re.fullmatch(r"ssh-ed25519 [a-zA-Z0-9+/]+=*", " ".join(info["host_pub"].split()[:2])),
          "Missing host pin")
    probe = PEER.read_text(encoding="utf-8")
    remote = phone_command(info["release"], probe, hashlib.sha256(VOICE.read_bytes()).hexdigest())
    with tempfile.TemporaryDirectory(prefix="akita-call-") as tmp:
        hosts = Path(tmp) / "known_hosts"
        hosts.write_text(" ".join([board.ALIAS] + info["host_pub"].split()[:2]) + "\n", encoding="ascii")
        ssh = board.ssh_args(hosts, False, source=source)
        ssh[-1] = remote
        mac = [sys.executable, "-I", "-B", "-u", "-c", probe, "--helper", str(args.helper),
               "--voice", str(VOICE), "--first", "answer"]
        procs = []
        passed = True
        try:
            for command in (ssh, mac):
                procs.append(await asyncio.create_subprocess_exec(
                    *command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, limit=256 * 1024, cwd=folder))
            report = await asyncio.wait_for(procs[0].stdout.readline(), 10)
            check(report == f"AKITA_MANJARO {info['release']}\n".encode("ascii"), "Board report failed")
            keys = [p["identity"] for p in await phase(procs, "public")]
            check(keys[0] != keys[1] and all(isinstance(k, str) and re.fullmatch("[a-f0-9]{64}", k)
                                           for k in keys), "Unexpected public identities")
            configs = [dict(peer=keys[1 - i], source=addresses[i], target=addresses[1 - i],
                            input=base64.b64encode(samples[i]).decode("ascii")) for i in range(2)]
            check(source == link(args.interface), "USB link changed")
            await send(procs, [json.dumps(c).encode("ascii") for c in configs])
            await phase(procs, "ready")
            print("Paired Pixel 8a and Mac. Two synthetic calls, no microphone or playback.", flush=True)
            for caller in range(2):
                check(source == link(args.interface), "USB link changed")
                await send(procs, [b"go", b"go"])
                active = await phase(procs, "active")
                check(all(x["dial"] is (i == caller) for i, x in enumerate(active)), "Wrong caller")
                print(f"{NAMES[caller]} called and the peer answered.", flush=True)
                results = await phase(procs, "closed")
                check(source == link(args.interface), "USB link changed")
                for i, result in enumerate(results):
                    pcm = unpack_result(result, i == caller)
                    corr, intel = score(samples[1 - i], pcm)
                    passed &= (result["got"] >= 490 and 9.5 <= result["seconds"] <= 10.5
                               and corr >= 0.74 and intel > 0.90)
                    print(f'{NAMES[i]} received {result["got"]}/500 frames. '
                          f'Peak packet gap {result["peak_gap_ms"]:.2f} ms. '
                          f'Correlation {corr:.5f}. STOI {intel:.5f}.', flush=True)
            for p in procs:
                p.stdin.close()
                check(await asyncio.wait_for(p.wait(), 9) == 0, "Endpoint exited unsuccessfully")
            check(passed, "Media thresholds missed")
            print("PASS. Both calls ended cleanly. Synthetic Opus only.")
        finally:
            await asyncio.gather(*(stop(p) for p in procs))


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("board", type=Path)
    cli.add_argument("--interface", required=True)
    cli.add_argument("--helper", required=True, type=Path)
    cli.add_argument("--samples", required=True, type=Path)
    args = cli.parse_args()
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    try:
        import numpy  # noqa: F401
        from scipy import signal  # noqa: F401
        from pystoi import stoi  # noqa: F401
        asyncio.run(asyncio.wait_for(test_calls(args), 90))
    except ImportError:
        raise SystemExit("Install numpy, scipy and pystoi in the host environment.") from None
    except (OSError, ValueError, RuntimeError, TypeError, wave.Error, EOFError, KeyError, TimeoutError):
        # Never log a subprocess command, a peer ID or a malformed audio message.
        raise SystemExit("Stopped. Check board, private inputs, helper, USB route and signal quality.") from None


if __name__ == "__main__":
    main()
