#!/usr/bin/env python3
"""Create private synthetic call test audio (DTMF markers plus optional speech)."""
import argparse
import io
import math
import pathlib
import shutil
import struct
import subprocess
import wave


def speech_samples(text: str, rate: int, voice: str | None = None) -> list[int] | None:
    binary = shutil.which("espeak-ng")
    if not binary:
        return None
    result = subprocess.run(
        [binary, "--stdout", "-s", "145", *(["-v", voice] if voice else []), text],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    with wave.open(io.BytesIO(result.stdout), "rb") as source:
        channels = source.getnchannels()
        width = source.getsampwidth()
        source_rate = source.getframerate()
        raw = source.readframes(source.getnframes())
    if channels != 1 or width != 2 or not raw:
        return None
    values = struct.unpack("<" + "h" * (len(raw) // 2), raw)
    count = round(len(values) * rate / source_rate)
    return [values[min(len(values) - 1, round(i * source_rate / rate))] for i in range(count)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=pathlib.Path)
    parser.add_argument("--iroh", action="store_true", help="Use two voices and a direct-call script")
    args = parser.parse_args()
    out = args.output_dir
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    out.chmod(0o700)
    rate = 8000
    entries = {
        "alice": ((697, 1209), "Alice says hello. This synthetic voice is testing the private SIP call. Bob, please reply."),
        "bob": ((770, 1336), "Bob replies. The return synthetic voice is clear. The local two-way call is working."),
    }
    voices = {}
    if args.iroh:
        entries = {
            "alice": ((697, 1209), "Hi Bob. This is Alice, calling from Manjaro Linux. Can you hear me on the other phone?"),
            "bob": ((770, 1336), "Hi Alice. I hear you clearly. Our two phones are talking directly to each other."),
        }
        voices = {"alice": "en-us+f3", "bob": "en-gb+m3"}
    all_speech = True
    for name, (frequencies, words) in entries.items():
        speech = speech_samples(words, rate, voices.get(name))
        if speech is None:
            all_speech = False
        tone = [
            int(2600 * math.sin(2 * math.pi * frequencies[0] * i / rate)
                + 2600 * math.sin(2 * math.pi * frequencies[1] * i / rate))
            for i in range(rate * 2)
        ]
        gap = [0] * (rate // 10)
        voice = speech if speech else tone
        samples = (tone + gap + voice + gap) * 3
        samples = (samples + [0] * (rate * 20))[: rate * 20]
        path = out / f"{name}-synthetic.wav"
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(struct.pack("<" + "h" * len(samples), *samples))
        path.chmod(0o600)
    print("yes" if all_speech else "no")


if __name__ == "__main__":
    main()
