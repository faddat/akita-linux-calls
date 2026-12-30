# SPDX-License-Identifier: GPL-2.0-only
"""Connect to the compact Akita RAM receiver over its verified macOS USB link."""

from contextlib import ExitStack
from importlib.util import module_from_spec, spec_from_file_location
from ipaddress import IPv4Address
from pathlib import Path
import re
import socket
import subprocess
import sys
import time


PEER = ("169.254.42.1", 24829)
# Darwin <netinet/in.h>. Some Python builds omit this constant.
IP_BOUND_IF = getattr(socket, "IP_BOUND_IF", 25)
ETHERNET = re.compile(r"en[0-9]{1,13}")
LINK_LOCAL = re.compile(r"^[ \t]+inet[ \t]+(169\.254\.\S+)", re.M)


def _verifier():
    # The standalone CLI can run under python -I. Never search the working
    # directory for a verifier or add it to the module search path.
    path = Path(__file__).resolve().parents[2] / "mac_ncm.py"
    spec = spec_from_file_location("mac_ncm", path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.verify


def _remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise TimeoutError
    return seconds


def _link(interface, verify, deadline):
    def output(*args):
        return subprocess.check_output(args, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       encoding="utf-8", env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
                                       timeout=min(2, _remaining(deadline)))

    configs = output("/sbin/ifconfig", "-a")
    # As in board.auto_source, exclude reserved /24s and all RAM peers.
    source, = LINK_LOCAL.findall(configs)
    ip = IPv4Address(source)
    if (not ip.is_link_local or ip.packed[2] in (0, 255)
            or source in (PEER[0], "169.254.43.1", "169.254.44.1")):
        raise ValueError
    blocks = re.split(r"(?=^\S)", configs, flags=re.M)
    config, = (block for block in blocks if LINK_LOCAL.search(block))
    name = config.partition(":")[0]
    if (not ETHERNET.fullmatch(name) or (interface is not None and name != interface)
            or sum(block.startswith(name + ":") for block in blocks) != 1):
        raise ValueError
    index = socket.if_nametoindex(name)
    verify(name, "akita", source, PEER[0], config, output)
    if index <= 0 or socket.if_nametoindex(name) != index:
        raise ValueError
    return name, index, source


def _attempt(interface, verify, deadline):
    name, index, source = _link(interface, verify, deadline)
    with ExitStack() as cleanup:
        connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        cleanup.callback(connection.close)
        connection.setsockopt(socket.IPPROTO_IP, IP_BOUND_IF, index)
        connection.bind((source, 0))

        def check_binding():
            if (connection.getsockopt(socket.IPPROTO_IP, IP_BOUND_IF) != index
                    or connection.getsockname()[0] != source):
                raise ValueError

        check_binding()
        connection.settimeout(min(1, _remaining(deadline)))
        connection.connect(PEER)
        if _link(name, verify, deadline) != (name, index, source) or connection.getpeername() != PEER:
            raise ValueError
        check_binding()
        _remaining(deadline)
        connection.settimeout(None)
        cleanup.pop_all()
        return connection


def connect(interface, *, timeout=60) -> socket.socket:
    """Return a blocking socket owned by the caller. None selects the sole USB link.

    The timeout covers discovery, TCP setup and the second verification. The
    caller must set any transfer timeout. No application data is exchanged here.
    """
    if sys.platform != "darwin":
        raise ValueError("The compact desktop USB connection requires macOS")
    if interface is not None and (not isinstance(interface, str) or not ETHERNET.fullmatch(interface)):
        raise ValueError("Select an Ethernet interface such as en9 or use automatic selection")
    if type(timeout) not in (int, float) or not 0 < timeout <= sys.float_info.max:
        raise ValueError("Expected a positive finite timeout")
    deadline = time.monotonic() + timeout
    try:
        verify = _verifier()
    except (OSError, ImportError, AttributeError, SyntaxError):
        raise ValueError("USB link verifier unavailable") from None
    while time.monotonic() < deadline:
        try:
            return _attempt(interface, verify, deadline)
        except (OSError, ValueError, subprocess.SubprocessError):
            # Interface creation, address assignment and receiver startup are
            # separate steps. Retry only after closing any partial connection.
            time.sleep(min(0.5, max(0, deadline - time.monotonic())))
    raise TimeoutError("No verified Pixel 8a USB receiver became ready in time") from None
