#!/usr/bin/env python3
"""Create 8 kHz mono copies of decoded codec captures for native/speech-check.py.

Uses polyphase filtering for 48 kHz Opus decode; does not modify the source.
Requires NumPy and SciPy in the host analysis environment.
"""
import argparse
import pathlib
import shutil
import wave

import numpy as np
from scipy.signal import resample_poly


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=pathlib.Path, help="one codec scenario directory")
    parser.add_argument("destination", type=pathlib.Path, help="new private analysis directory")
    args = parser.parse_args()
    source, destination = args.source, args.destination
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    reference = source / "reference" if (source / "reference").is_dir() else source / "stimuli"
    shutil.copytree(reference, destination / "stimuli")
    converted = []
    for user in ("alice", "bob"):
        target = destination / user / "dump"
        target.mkdir(mode=0o700, parents=True)
        recordings = list((source / user / "dump").glob("*-dec.wav"))
        if len(recordings) != 1:
            raise SystemExit(f"{user}: expected one decoded WAV, found {len(recordings)}")
        input_path = recordings[0]
        with wave.open(str(input_path), "rb") as wav:
            channels, width, rate = wav.getnchannels(), wav.getsampwidth(), wav.getframerate()
            pcm = wav.readframes(wav.getnframes())
        if width != 2 or channels != 1 or rate not in (8000, 48000):
            raise SystemExit(f"unsupported PCM format {channels}ch/{rate}Hz/{width}byte: {input_path}")
        values = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
        if rate == 48000:
            values = resample_poly(values, 1, 6, window=("kaiser", 5.0))
        values = np.clip(np.rint(values), -32768, 32767).astype("<i2")
        output_path = target / input_path.name
        with wave.open(str(output_path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(8000)
            wav.writeframes(values.tobytes())
        converted.append({"user": user, "source_rate_hz": rate, "analysis_rate_hz": 8000,
                          "seconds": round(len(values) / 8000, 3), "file": str(output_path)})
    print(converted)


if __name__ == "__main__":
    main()
