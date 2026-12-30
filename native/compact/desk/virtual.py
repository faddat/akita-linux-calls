# SPDX-License-Identifier: GPL-2.0-only
"""Build diskless Compact Desktop QEMU arguments. The caller owns launch and cleanup."""

from pathlib import Path

from .. import preview


def compact_link(folder: Path, peer_fd: int, *, headless=False, accel=None) -> list[str]:
    """One compact handset and an inherited private link, without an uploader."""
    if type(peer_fd) is not int or peer_fd < 3:
        raise ValueError("Expected a private datagram socket")
    argv = preview.command(folder, pair=True, headless=headless, accel=accel)
    lan = argv.index("-netdev") + 1
    if argv.count("-netdev") != 1 or not argv[lan].startswith("stream,id=lan,"):
        raise ValueError("Unexpected preview network")
    argv[lan] = f"socket,id=lan,fd={peer_fd}"
    return argv


def _upload(backend, ports):
    forwards = ",".join(f"hostfwd=tcp:127.0.0.1:{port}-10.77.0.{peer}:24829"
                        for peer, port in enumerate(ports, 1))
    return (f"user,id={backend},restrict=on,ipv6=off,net=10.77.0.0/24,"
            f"host=10.77.0.254,dhcpstart=10.77.0.11,{forwards}")


def command(folder: Path, peer: int = 1, *, pair=False, headless=False, accel=None, peer_fd=None,
            ports: tuple[int, ...]) -> list[str]:
    """Pass one port per phone in peer order, or () to omit upload networking.

    Both phones take the same tuple and private working directory. The caller
    validates the bundle and waits for phone 1's link.sock before starting 2.
    """
    if type(pair) is not bool or type(peer) is not int or peer not in ((1, 2) if pair else (1,)):
        raise ValueError("Invalid phone number or pairing mode")
    if peer_fd is not None and (type(peer_fd) is not int or peer_fd < 3 or pair or not ports):
        raise ValueError("Mac link needs exactly one phone with a pack")
    if (type(ports) is not tuple or len(ports) not in (0, 2 if pair else 1)
            or any(type(p) is not int or not 1024 <= p <= 65535 for p in ports)
            or len(set(ports)) != len(ports)):
        raise ValueError("Use one distinct unprivileged TCP port per phone or an empty tuple")

    # The paired preview supplies the pinned eth0 even for a single upload.
    argv = preview.command(folder, peer, pair=pair or bool(ports), headless=headless, accel=accel)
    argv[argv.index("-m") + 1] = "4G"
    argv.extend(["-audiodev", "none,id=quiet", "-device", "virtio-sound-pci,audiodev=quiet"])
    if not ports or peer == 2:
        return argv

    lan = argv.index("-netdev") + 1
    if not pair and peer_fd is None:
        argv[lan] = _upload("lan", ports)
    else:
        # Only phone 1 binds host ports. Its NIC, a private Unix socket to
        # its peer and the restricted uploader share one Ethernet segment.
        stream = (argv[lan].replace("stream,id=lan,", "stream,id=link,", 1) if pair
                  else f"socket,id=link,fd={peer_fd}")
        argv[lan:lan + 1] = [
            stream,
            "-netdev", "hubport,id=wire,hubid=0,netdev=link",
            "-netdev", _upload("pack", ports),
            "-netdev", "hubport,id=upload,hubid=0,netdev=pack",
            "-netdev", "hubport,id=lan,hubid=0",
        ]
    return argv
