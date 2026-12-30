#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Make three small, original media fixtures with local, offline tools."""

import argparse
from array import array
import json
from math import pi, sin, tau
from pathlib import Path
from subprocess import PIPE, Popen, run
import sys
from tempfile import TemporaryDirectory
import wave

if __package__:
    from .landscape import scene
else:
    from landscape import scene


AUDIO = "Dawn-Check.flac"
STILL = "Jade-Summit.png"
MOVIE = "Morning-Tide.webm"
SPEECH = (
    "Good morning. You are listening to a sound check on Manjaro ARM. "
    "One. Two. Three. End of test."
)
TAGS = {
    "title": "Dawn Check",
    "artist": "Manjaro ARM",
    "album": "Mountain Light",
    "album_artist": "Manjaro ARM",
    "track": "1",
}
FPS, SECONDS = 24, 6
FFMPEG = ["ffmpeg", "-nostdin", "-v", "error", "-xerror"]
CLEAN = ["-map_metadata", "-1", "-fflags", "+bitexact"]


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def audio(folder, speech):
    if speech is None:
        speech = folder / "voice.wav"
        run(["espeak-ng", "-v", "en-us", "-s", "143", "-w", speech, SPEECH], check=True)
    with wave.open(str(speech), "rb") as wav:
        rate = wav.getframerate()
        count = wav.getnframes()
        require(
            rate == 22050
            and wav.getnchannels() == 1
            and wav.getsampwidth() == 2
            and 4 * rate <= count <= 20 * rate,
            "Expected short mono eSpeak PCM at 22050 Hz",
        )
        data = wav.readframes(count)
    require(len(data) == 2 * count, "Truncated speech")
    samples = array("h", data)
    if sys.byteorder != "little":
        samples.byteswap()
    peak = max(map(abs, samples))
    require(peak > 0, "Silent speech")
    # One continuous 400 ms frequency sweep with a tapered envelope.
    n = rate * 2 // 5
    clip = array("h", [0]) * (rate // 5)
    for i in range(n):
        t = i / rate
        phase = tau * (570 * t + 525 * t * t)
        clip.append(round(2800 * sin(phase) * sin(pi * i / n) ** 2))
    clip.extend([0] * (rate // 2))
    clip.extend(round(s * 15000 / peak) for s in samples)
    clip.extend([0] * (rate // 2))
    if sys.byteorder != "little":
        clip.byteswap()
    tags = [item for k, v in TAGS.items() for item in ("-metadata", f"{k}={v}")]
    run(
        [
            *FFMPEG,
            "-f",
            "s16le",
            "-ar",
            str(rate),
            "-ac",
            "1",
            "-i",
            "pipe:0",
            *CLEAN,
            *tags,
            "-ar",
            "44100",
            "-sample_fmt",
            "s16",
            "-c:a",
            "flac",
            "-flags:a",
            "+bitexact",
            "-compression_level",
            "8",
            folder / AUDIO,
        ],
        input=clip.tobytes(),
        check=True,
    )


def render(t, width):
    return run(
        ["rsvg-convert", "--width", str(width), "--format", "png"],
        input=scene(t),
        stdout=PIPE,
        check=True,
    ).stdout


def graphics(folder):
    (folder / STILL).write_bytes(render(SECONDS / 2, 1600))
    # Pipe frames straight to VP8. No screen capture, audio input or frame files.
    with Popen(
        [
            *FFMPEG,
            "-f",
            "image2pipe",
            "-framerate",
            str(FPS),
            "-c:v",
            "png",
            "-i",
            "pipe:0",
            *CLEAN,
            "-an",
            "-c:v",
            "libvpx",
            "-pix_fmt",
            "yuv420p",
            "-flags:v",
            "+bitexact",
            "-threads",
            "2",
            "-deadline",
            "good",
            "-cpu-used",
            "2",
            "-g",
            "72",
            "-crf",
            "9",
            "-b:v",
            "700k",
            folder / MOVIE,
        ],
        stdin=PIPE,
    ) as proc:
        for frame in range(FPS * SECONDS):
            proc.stdin.write(render(frame / FPS, 800))
    require(proc.returncode == 0, "VP8 encoding failed")


def verify(folder):
    for filename, codec in ((AUDIO, "flac"), (STILL, "png"), (MOVIE, "vp8")):
        path = folder / filename
        require(
            path.is_file() and not path.is_symlink(), "Expected a regular media file"
        )
        info = json.loads(
            run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-print_format",
                    "json",
                    "-count_frames",
                    "-show_streams",
                    "-show_format",
                    path,
                ],
                stdout=PIPE,
                check=True,
            ).stdout
        )
        require(len(info["streams"]) == 1, "Expected a single stream")
        stream, fmt = info["streams"][0], info["format"]
        require(stream["codec_name"] == codec, "Unexpected codec")
        tags = {k.lower(): v for k, v in fmt.get("tags", {}).items()}
        extra = {k.lower(): v for k, v in stream.get("tags", {}).items()}
        if filename == AUDIO:
            require(tags == TAGS and not extra, "Unexpected FLAC tags")
            require(
                stream["sample_fmt"] == "s16"
                and stream["channels"] == 1
                and stream["sample_rate"] == "44100"
                and float(fmt["duration"]) > 5,
                "Incorrect audio format",
            )
        elif filename == STILL:
            require(not tags and not extra, "Unexpected PNG metadata")
            require(
                (stream["width"], stream["height"]) == (1600, 1000),
                "Incorrect PNG size",
            )
        else:
            require(
                (stream["width"], stream["height"]) == (800, 500)
                and stream["pix_fmt"] == "yuv420p"
                and stream["r_frame_rate"] == f"{FPS}/1"
                and float(fmt["duration"]) == SECONDS
                and int(stream["nb_read_frames"]) == FPS * SECONDS,
                "Incorrect video format",
            )
            require(
                set(tags) <= {"encoder"} and set(extra) <= {"encoder", "duration"},
                "Unexpected WebM metadata",
            )
        run([*FFMPEG, "-i", path, "-map", "0", "-f", "null", "-"], check=True)
        print(f"{filename}  {codec}  {path.stat().st_size:,} bytes")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--speech", type=Path, help="Use the existing eSpeak WAV")
    mode.add_argument(
        "--check", action="store_true", help="Check existing outputs only"
    )
    args = parser.parse_args()
    if args.check:
        verify(args.output)
        return
    args.output.mkdir(exist_ok=True)
    names = (AUDIO, STILL, MOVIE)
    require(
        not args.output.is_symlink()
        and all(
            not (args.output / n).exists() and not (args.output / n).is_symlink()
            for n in names
        ),
        "Use a fresh output directory",
    )
    with TemporaryDirectory(dir=args.output) as tmp:
        folder = Path(tmp)
        audio(folder, args.speech)
        graphics(folder)
        verify(folder)
        for name in names:
            (folder / name).rename(args.output / name)


if __name__ == "__main__":
    main()
