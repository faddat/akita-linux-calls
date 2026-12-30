# SPDX-License-Identifier: GPL-2.0-only
"""Discover the physical Akita panel once before Phosh starts. No modesetting."""

import ctypes as ct
import os
from pathlib import Path
import re
import stat


# Read only the public struct prefixes needed from xf86drmMode.h. libdrm
# allocates and frees both objects. Never pass a Python-allocated struct.
class _Resources(ct.Structure):
    _fields_ = [
        ("count_fbs", ct.c_int), ("fbs", ct.POINTER(ct.c_uint32)),
        ("count_crtcs", ct.c_int), ("crtcs", ct.POINTER(ct.c_uint32)),
        ("count_connectors", ct.c_int), ("connectors", ct.POINTER(ct.c_uint32)),
    ]


class _Connector(ct.Structure):
    _fields_ = [
        ("connector_id", ct.c_uint32), ("encoder_id", ct.c_uint32),
        ("connector_type", ct.c_uint32), ("connector_type_id", ct.c_uint32),
        ("connection", ct.c_int),
    ]


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _query(fd, expected_id):
    lib = ct.CDLL("libdrm.so.2")
    lib.drmModeGetResources.argtypes = [ct.c_int]
    lib.drmModeGetResources.restype = ct.POINTER(_Resources)
    lib.drmModeFreeResources.argtypes = [ct.POINTER(_Resources)]
    lib.drmModeFreeResources.restype = None
    lib.drmModeGetConnector.argtypes = [ct.c_int, ct.c_uint32]
    lib.drmModeGetConnector.restype = ct.POINTER(_Connector)
    lib.drmModeFreeConnector.argtypes = [ct.POINTER(_Connector)]
    lib.drmModeFreeConnector.restype = None

    resources = lib.drmModeGetResources(fd)
    _require(resources, "Unable to inspect DRM resources")
    try:
        info = resources.contents
        _require(info.count_connectors == 1 and info.connectors and info.connectors[0] == expected_id,
                 "Expected the single Akita DSI connector")
        connector = lib.drmModeGetConnector(fd, expected_id)
        _require(connector, "DRM connector query failed")
        try:
            panel = connector.contents
            # DRM_MODE_CONNECTOR_DSI = 16, DRM_MODE_CONNECTED = 1.
            _require((panel.connector_id, panel.connector_type, panel.connector_type_id,
                      panel.connection) == (expected_id, 16, 1, 1), "Unexpected DRM connector response")
        finally:
            lib.drmModeFreeConnector(connector)
    finally:
        lib.drmModeFreeResources(resources)


def _panel(root):
    drm = root / "sys/class/drm"
    driver = root / "sys/bus/platform/drivers/gs-decon"
    _require(driver.is_dir(), "Missing gs-decon driver")
    cards = [p for p in drm.iterdir() if re.fullmatch(r"card[0-9]+", p.name)
             and (p / "device/driver").resolve() == driver]
    _require(len(cards) == 1, "Expected one gs-decon card")
    card = cards[0]
    panels = list(drm.glob("card*-DSI-*"))
    _require(panels == [drm / f"{card.name}-DSI-1"], "Expected one Akita DSI-1 connector")
    panel = panels[0]
    number = int(card.name[4:])
    # The Akita lab only uses the primary DRM minor range, never render/control nodes.
    _require(0 <= number < 64 and card.name == f"card{number}"
             and (card / "dev").read_bytes() == f"226:{number}\n".encode(), "Unexpected DRM device number")
    identifier = (panel / "connector_id").read_bytes()
    _require(re.fullmatch(rb"[1-9][0-9]{0,9}\n", identifier) and int(identifier) < 2**32,
             "Invalid DRM connector ID")
    return panel, root / "dev/dri" / card.name, os.makedev(226, number), int(identifier)


def _check_node(info, expected):
    _require(stat.S_ISCHR(info.st_mode) and info.st_rdev == expected, "DRM character device mismatch")


def _connected(panel):
    return ((panel / "status").read_bytes() == b"connected\n"
            and b"1080x2400" in (panel / "modes").read_bytes().splitlines())


def query_akita(root=Path("/")) -> bool:
    """Query an unknown Akita panel. Return False for an already discovered panel.

    The caller verifies the fresh RAM session before this call and still runs
    normal display discovery afterward. A failed query never authorizes a seat.
    """
    root = Path(root).resolve(strict=True)
    _require((root / "proc/device-tree/compatible").read_bytes() == b"google,zuma-akita\0google,zuma\0"
             and (root / "run/akita/transport").read_bytes() == b"akita usb0 169.254.42.1\n"
             and b"akita.lab=virt" not in (root / "proc/cmdline").read_bytes().split(),
             "Expected a physical Akita RAM session")
    return _query_panel(root)


def query_embedded(root=Path("/")) -> bool:
    """Use the same DRM query on the embedded Akita build without USB access."""
    root = Path(root).resolve(strict=True)
    _require((root / "proc/device-tree/compatible").read_bytes() == b"google,zuma-akita\0google,zuma\0"
             and (root / "run/akita/boot-source").read_bytes() == b"embedded\n"
             and (root / "run/akita/model").read_bytes() == b"akita\n"
             and (root / "etc/akita-compact-mode").read_bytes() == b"akita\n"
             and not any(arg == b"--" or arg.startswith((b"akita.lab", b"akita.panel", b"akita.peer"))
                         for arg in (root / "proc/cmdline").read_bytes().split()),
             "Expected an embedded Akita RAM session")
    return _query_panel(root)


def _query_panel(root):
    panel, node, rdev, identifier = _panel(root)
    if _connected(panel):
        return False
    _require((panel / "status").read_bytes() == b"unknown\n" and not (panel / "modes").read_bytes(),
             "Expected an unknown Akita connector without cached modes")
    _check_node(node.lstat(), rdev)
    fd = os.open(node, os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
    try:
        _check_node(os.fstat(fd), rdev)
        _query(fd, identifier)
    finally:
        os.close(fd)
    _require(_panel(root) == (panel, node, rdev, identifier) and _connected(panel),
             "Akita panel did not report connected 1080x2400 after discovery")
    return True
