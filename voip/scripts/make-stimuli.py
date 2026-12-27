#!/usr/bin/env python3
"""Create private synthetic SIP test audio (DTMF markers plus optional speech)."""
import io
import math
import pathlib
import shutil
import struct
import subprocess
import sys
import wave


def speech_samples(text: str, rate: int) -> list[int] | None:
    binary = shutil.which("espeak-ng")
    if not binary:
        return None
    result = subprocess.run(
        [binary, "--stdout", "-s", "145", text],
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
    if len(sys.argv) != 2:
        raise SystemExit("usage: make-stimuli.py OUTPUT_DIR")
    out = pathlib.Path(sys.argv[1])
    out.mkdir(mode=0o700, parents=True, exist_ok=True)
    out.chmod(0o700)
    rate = 8000
    entries = {
        "alice": ((697, 1209), "Alice says hello. This synthetic voice is testing the private SIP call. Bob, please reply."),
        "bob": ((770, 1336), "Bob replies. The return synthetic voice is clear. The local two-way call is working."),
    }
    all_speech = True
    for name, (frequencies, words) in entries.items():
        speech = speech_samples(words, rate)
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
