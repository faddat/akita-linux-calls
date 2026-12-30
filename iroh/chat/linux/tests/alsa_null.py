#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Test the Linux PCM worker with real libasound and synthetic files only.

Run standalone in an isolated Linux lab with python3 -IB tests/alsa_null.py.
The test substitutes the USB identity and PCM name. It cannot qualify a
headset, hardware timing, resampling, permissions or a real audio route.
"""
from contextlib import chdir
import ctypes as C
import os
from pathlib import Path
import resource
import signal
import stat
import struct
import sys
import tempfile
import time


LINUX = Path(__file__).resolve().parents[1]
CONFIG = b"""
pcm.fixture_input {
    type file
    slave.pcm { type null }
    file "copy.raw"
    infile "input.raw"
    format "raw"
}
pcm.fixture_output {
    type file
    slave.pcm { type null }
    file "output.raw"
    format "raw"
}
"""
MIC = struct.pack("<320h", *(i - 160 for i in range(320)))
RX = struct.pack("<320h", *(160 - i for i in range(320)))
MUTED_RX = struct.pack("<320h", *(i % 17 for i in range(320)))


def check(condition):
    if not condition:
        raise ValueError


class Files:
    """Only two literal names ever reach ALSA, using our explicit local config."""

    def __init__(self, lib):
        self.lib = lib
        self.config = C.c_void_p()
        self.opened = []
        ref = C.POINTER(C.c_void_p)
        lib.snd_config_load_string.argtypes = [ref, C.c_char_p, C.c_size_t]
        lib.snd_config_delete.argtypes = [C.c_void_p]
        lib.snd_pcm_open_lconf.argtypes = [ref, C.c_char_p, C.c_int, C.c_int, C.c_void_p]
        lib.snd_pcm_type.argtypes = [C.c_void_p]
        lib.snd_pcm_type_name.argtypes = [C.c_int]
        lib.snd_pcm_type_name.restype = C.c_char_p
        check(lib.snd_config_load_string(C.byref(self.config), CONFIG, len(CONFIG)) == 0 and self.config)

    def __getattr__(self, name):
        return getattr(self.lib, name)

    def snd_pcm_open(self, dst, name, direction, flags):
        # Never forward the application's plughw string to the actual library.
        check(name == b"plughw:-1,0,0" and flags == 1 and self.opened + [direction] in ([1], [1, 0]))
        pcm_name = (b"fixture_output", b"fixture_input")[direction]
        check(self.lib.snd_pcm_open_lconf(dst, pcm_name, direction, flags, self.config) == 0)
        pcm = C.cast(dst, C.POINTER(C.c_void_p))[0]
        if self.lib.snd_pcm_type_name(self.lib.snd_pcm_type(pcm)).lower() != b"file":
            self.lib.snd_pcm_close(pcm)
            raise ValueError
        self.opened.append(direction)
        return 0

    def snd_pcm_info_get_card(self, info):
        # The null plugin has no physical card. Keep all other info checks real.
        check(self.lib.snd_pcm_info_get_card(info) in (-1, 0))
        return -1


def exercise(audio, files):
    pinned = object()

    def synthetic_identity(card, *, check_access):
        check(card == -1 and check_access)
        return pinned

    # Private standalone process. Keep the guards in place until exit, even
    # on a timeout. Never call the headset selector or inspect sysfs.
    audio.identity = synthetic_identity
    audio.alsa = lambda: files
    device = audio.Audio(-1, pinned)
    try:
        device.start()
        for muted in (False, True, False):
            device.mute(muted)
            device.receive_before(bytes(640), 0)
            received = 0
            for _ in range(20):
                device.receive(MUTED_RX if muted else RX)
                time.sleep(0.009)
                frame = device.capture()
                if frame is not None:
                    check(not muted and frame == MIC and device.capture_ns is not None)
                    received += 1
            check(received == 0 if muted else received > 0)
    finally:
        device.stop()
        device.worker.join(timeout=1)
        check(not device.worker.is_alive())
        check(files.lib.snd_config_delete(files.config) == 0)
    check(files.opened == [1, 0] and device.stopped.is_set())
    sink = Path("output.raw")
    check(0 < sink.stat().st_size <= 60 * 640)
    result = sink.read_bytes()
    frames = [result[n:n+640] for n in range(0, len(result), 640)]
    check(set(frames) == {RX, MUTED_RX} and frames[0] == frames[-1] == RX)


def run():
    check(sys.platform == "linux" and sys.flags.isolated and len(sys.argv) == 1)
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.alarm(10)
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp, chdir(tmp):
        work = Path(tmp)
        check(work.resolve(strict=True) == work and work.stat().st_uid == os.geteuid()
              and stat.S_IMODE(work.stat().st_mode) == 0o700)
        config = work / "alsa.conf"
        config.write_bytes(CONFIG)
        (work / "input.raw").write_bytes(MIC * 1024)
        os.environ.clear()
        os.environ.update(HOME=tmp, XDG_CONFIG_HOME=tmp, ALSA_CONFIG_PATH=str(config),
                          ALSA_CONFIG_DIR=tmp, ALSA_PLUGIN_DIR=tmp, LC_ALL="C")
        check(config.read_bytes() == CONFIG and stat.S_IMODE(config.stat().st_mode) == 0o600)
        sys.path.insert(0, str(LINUX))
        import voice_alsa as audio

        exercise(audio, Files(audio.alsa()))
    signal.alarm(0)


if __name__ == "__main__":
    try:
        run()
    except (Exception, KeyboardInterrupt):
        sys.exit("FAIL isolated ALSA file/null test")
    print("PASS isolated ALSA capture, playback, mute, resume and stop")
