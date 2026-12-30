# Offline samples for Manjaro ARM

These three files exercise library indexing, still-image rendering and
video playback without downloading media or accessing a camera or microphone.

| App | File | What to check |
| --- | --- | --- |
| GNOME Music | `Dawn-Check.flac` | Track 1, **Dawn Check**, on **Mountain Light**. Artist and album artist are **Manjaro ARM**. A 400 ms frequency sweep precedes a synthesized sound check. Mono, 16-bit, 44.1 kHz. |
| Loupe | `Jade-Summit.png` | A coral sailboat on a mountain lake. Zoom in on the birds and reflected trees. The PNG is 1600 × 1000. |
| Clapper | `Morning-Tide.webm` | The boat crosses the lake while birds fly past the rising sun. Silent VP8, 800 × 500, 24 fps, 144 frames over six seconds. |

## Generate

Use local Python 3, librsvg's `rsvg-convert`, FFmpeg with libvpx, ffprobe
and eSpeak NG. Set `MEDIA` to a fresh output directory outside this checkout.
Its parent must exist. Run from the repository root.

```sh
python3 -B native/apps/samples/generate.py "$MEDIA"
python3 -B native/apps/samples/generate.py --check "$MEDIA"
```

If eSpeak NG is available elsewhere, the generator also accepts its
existing 22,050 Hz mono 16-bit PCM WAV. Supply this option on the generation
command in place of the first command above.

```sh
python3 -B native/apps/samples/generate.py --speech "$SPEECH_WAV" "$MEDIA"
```

The exact speech text and voice settings are in [generate.py](generate.py).
Only PCM samples are taken from that WAV. The generator sets new library tags.
[landscape.py](landscape.py) draws the still and each video frame from
original SVG paths. Frames go straight to the encoder.

Generation validates each output before placing it in the destination.
`--check` repeats the stream, format, tag and full decode checks with
ffprobe and FFmpeg. For app tests, place the files in the test user's
Music, Pictures and Videos folders. Check GNOME Music after indexing.
GStreamer playback needs the FLAC, Matroska and VP8 plugins. The host
checks do not exercise the guest's plugin set or media indexer.
