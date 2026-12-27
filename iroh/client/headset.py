# SPDX-License-Identifier: GPL-2.0-only
"""Opt-in, pinned USB Audio card for answered Linux calls."""
import ctypes as C
from functools import cache
import os
from os import lstat
from pathlib import Path
import re
import stat
import threading

import voice


_SYS = Path("/sys")
_SND = Path("/dev/snd")
_ERROR = "USB headset unavailable"
_POLL_INTERVAL = 0.25


def _require(condition):
    if not condition:
        raise ValueError(_ERROR)


def _check_number(card):
    _require(type(card) is int and 0 <= card < 32)


def _text(path):
    return path.read_text(encoding="ascii").strip().lower()


def _check_roles():
    # The USB tree establishes host enumeration even on systems with no
    # role-switch attributes. Reject an explicitly contradictory data role.
    for pattern in ("usb_role/*/role", "typec/*/data_role"):
        for path in (_SYS / "class").glob(pattern):
            value = _text(path)
            selected = re.search(r"\[([^]]+)\]", value)
            _require((selected[1] if selected else value) == "host")


def _endpoint(sound, card_path, name):
    pcm = (sound / name).resolve(strict=True)
    _require(pcm.parent == card_path and pcm.name == name)
    node = lstat(_SND / name)
    _require(stat.S_ISCHR(node.st_mode))
    # Check the actual character device against the kernel's major/minor pair.
    major, minor = os.major(node.st_rdev), os.minor(node.st_rdev)
    _require(_text(pcm / "dev") == f"{major}:{minor}")
    return node.st_rdev, node.st_dev, node.st_ino


def _identity(card):
    """Passive check of one selected card. No scanning for substitute devices."""
    _check_number(card)
    try:
        sound = _SYS / "class/sound"
        card_path = (sound / f"card{card}").resolve(strict=True)
        interface = (card_path / "device").resolve(strict=True)
        interface.relative_to((_SYS / "devices").resolve(strict=True))
        card_path.relative_to(interface)
        _require(card_path.name == f"card{card}")
        device = interface.parent
        bus = re.fullmatch(r"([0-9]+)-[0-9]+(?:\.[0-9]+)*", device.name)
        _require(bus and re.fullmatch(re.escape(device.name) + r":[0-9]+\.[0-9]+", interface.name))
        _require(_text(interface / "bInterfaceClass") == "01")
        driver = (_SYS / "bus/usb/drivers/snd-usb-audio").resolve(strict=True)
        _require((interface / "driver").resolve(strict=True) == driver)
        hub = next(p for p in device.parents if p.name == "usb" + bus[1])
        _require(_text(hub / "bDeviceClass") == "09" and _text(hub / "devnum") == "1")
        address = int(_text(device / "devnum"))
        _require(1 < address <= 127)
        _check_roles()
        capture = _endpoint(sound, card_path, f"pcmC{card}D0c")
        playback = _endpoint(sound, card_path, f"pcmC{card}D0p")
        _require(capture[0] != playback[0])
        # A reused card number or USB port must not silently select a replacement.
        return card_path, card_path.stat().st_ino, address, capture, playback
    except (OSError, RuntimeError, StopIteration, ValueError):
        raise ValueError(_ERROR) from None


@cache
def _bind_metadata(lib):
    ptr, num = C.c_void_p, C.c_int
    for name in ("snd_pcm_info", "snd_pcm_hw_params"):
        voice._bind(lib, name + "_malloc", num, C.POINTER(ptr))
        voice._bind(lib, name + "_free", None, ptr)
    voice._bind(lib, "snd_pcm_info", num, ptr, ptr)
    for name in ("card", "stream"):
        voice._bind(lib, "snd_pcm_info_get_" + name, num, ptr)
    for name in ("device", "subdevice"):
        voice._bind(lib, "snd_pcm_info_get_" + name, C.c_uint, ptr)
    voice._bind(lib, "snd_pcm_hw_params_current", num, ptr, ptr)
    voice._bind(lib, "snd_pcm_hw_params_is_half_duplex", num, ptr)


def _verify_handle(lib, pcm, card, capture):
    """Check the resolved ALSA plugin route after configuration, before use."""
    _bind_metadata(lib)
    info, params = C.c_void_p(), C.c_void_p()
    voice._check(lib.snd_pcm_info_malloc(C.byref(info)))
    try:
        voice._check(lib.snd_pcm_info(pcm, info))
        _require(lib.snd_pcm_info_get_card(info) == card)
        _require(lib.snd_pcm_info_get_device(info) == 0)
        _require(lib.snd_pcm_info_get_subdevice(info) == 0)
        _require(lib.snd_pcm_info_get_stream(info) == int(capture))
    finally:
        lib.snd_pcm_info_free(info)
    voice._check(lib.snd_pcm_hw_params_malloc(C.byref(params)))
    try:
        voice._check(lib.snd_pcm_hw_params_current(pcm, params))
        _require(lib.snd_pcm_hw_params_is_half_duplex(params) == 0)
    finally:
        lib.snd_pcm_hw_params_free(params)


class HeadsetVoice(voice.Voice):
    """Use only the caller-selected USB card, with one instance per call."""

    def __init__(self, on_packet, on_error, *, card: int):
        _check_number(card)
        super().__init__(on_packet, on_error)
        self._card = card
        self._pinned = None
        self._duplex = threading.Barrier(2, timeout=3)

    def _check_identity(self):
        current = _identity(self._card)
        with self._lock:
            if self._pinned is None:
                self._pinned = current
            _require(current == self._pinned)

    def _verify(self, lib, pcm, capture):
        _verify_handle(lib, pcm, self._card, capture)
        self._check_identity()
        # Both handles must be open, configured and verified before either
        # the first capture start or the first playback write can proceed.
        self._duplex.wait()

    def _stream(self, capture):
        self._check_identity()
        device = f"plughw:{self._card},0,0".encode("ascii")
        return voice._stream(capture, self._stopped, device=device,
                             resample=True, verify=self._verify)

    def _watch(self):
        # ALSA normally reports removal directly. Also notice disappearance
        # or replacement if a plugin keeps returning EAGAIN or buffered data.
        while not self._stopped.wait(_POLL_INTERVAL):
            self._check_identity()

    def start(self):
        with self._lock:
            if self._workers or self._stopped.is_set():
                return
            super().start()
            watch = threading.Thread(target=self._run, args=(self._watch,), daemon=True)
            watch.start()
            self._workers.append(watch)

    def _shutdown(self):
        first = super()._shutdown()
        self._duplex.abort()  # Release a peer waiting for a failed open.
        return first


def headset_factory(card: int):
    """Pin at launcher preflight, then revalidate on each answered call."""
    selected = _identity(card)

    def create(on_packet, on_error):
        call = HeadsetVoice(on_packet, on_error, card=card)
        call._pinned = selected
        return call

    return create
