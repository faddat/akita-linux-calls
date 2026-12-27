"""Input policy for the local SIP test dialer."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit


DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5062
EXTENSION = re.compile(r"^[A-Za-z0-9_.*-]{1,32}$")
EMERGENCY_CODES = {"000", "111", "110", "112", "113", "117", "118", "119", "911", "999"}


class DialTargetError(ValueError):
    pass


def validate_account(value: str, field: str = "Account") -> str:
    value = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", value):
        raise DialTargetError(f"{field} may contain only letters, digits, dot, dash, or underscore.")
    return value


def validate_secret(value: str) -> str:
    if len(value) > 128 or any(not 33 <= ord(ch) <= 126 or ch in ";\"'<>\\," for ch in value):
        raise DialTargetError("Use up to 128 printable ASCII characters without spaces or SIP separators.")
    return value


def validate_private_bind(value: str) -> str:
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError as exc:
        raise DialTargetError("Enter the phone's private IPv4 address for the SIP bind.") from exc
    if address.version != 4 or not (address.is_loopback or any(
        address in ipaddress.ip_network(network)
        for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
    )):
        raise DialTargetError("The SIP bind must be loopback or a private IPv4 address.")
    return str(address)


def make_target(text: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> str:
    """Turn a test extension into a SIP URI, refusing routable public targets.

    The only accepted network destinations are loopback, RFC1918 IPv4, and
    explicitly local `.local` names. The UI never starts a call while editing.
    """
    value = text.strip()
    if not value:
        raise DialTargetError("Enter a local test extension first.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise DialTargetError("Control characters are not allowed.")
    if value.lower().startswith("sip:"):
        try:
            parsed = urlsplit("//" + value[4:])
        except ValueError as exc:
            raise DialTargetError("Invalid SIP address.") from exc
        if not parsed.username or parsed.password is not None:
            raise DialTargetError("Use sip:extension@local-host[:port] without credentials.")
        if parsed.path or parsed.query or parsed.fragment:
            raise DialTargetError("This test dialer accepts a plain SIP address only.")
        host = parsed.hostname or ""
        try:
            parsed_port = parsed.port
            port = DEFAULT_PORT if parsed_port is None else parsed_port
        except ValueError as exc:
            raise DialTargetError("Port must be a number from 1 to 65535.") from exc
        value = parsed.username
    elif "@" in value:
        user, raw_host = value.split("@", 1)
        if not raw_host or ":" in raw_host and raw_host.count(":") > 1:
            raise DialTargetError("Use extension@local-host[:port].")
        host = raw_host
        value = user
        if ":" in host:
            host, raw_port = host.rsplit(":", 1)
            if not raw_port.isdecimal():
                raise DialTargetError("Port must be a number from 1 to 65535.")
            port = int(raw_port)

    if not EXTENSION.fullmatch(value):
        raise DialTargetError("Use a local extension (letters, digits, dot, dash, underscore).")
    if value in EMERGENCY_CODES:
        raise DialTargetError("Emergency numbers are not supported by this test dialer.")
    if not (1 <= int(port) <= 65535):
        raise DialTargetError("Port must be a number from 1 to 65535.")

    normalized = host.strip().lower().rstrip(".")
    if normalized == "localhost":
        normalized = "127.0.0.1"
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        if not normalized.endswith(".local") or not re.fullmatch(r"[a-z0-9.-]+", normalized):
            raise DialTargetError("For safety, use loopback, a private IPv4 address, or a .local host.")
        if normalized.startswith(".") or ".." in normalized:
            raise DialTargetError("Enter a valid .local host name.")
    else:
        private_ranges = (
            ipaddress.ip_network("10.0.0.0/8"),
            ipaddress.ip_network("172.16.0.0/12"),
            ipaddress.ip_network("192.168.0.0/16"),
        )
        local = address.version == 4 and (
            address.is_loopback or any(address in network for network in private_ranges)
        )
        if not local:
            raise DialTargetError("Public and non-local SIP destinations are blocked by this test dialer.")

    return f"sip:{value}@{normalized}:{int(port)}"


def configured_target(text: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> str:
    """Never allow text in the extension field to override the selected peer."""
    target = make_target(text, host, port)
    selected = make_target("test", host, port)
    if target.partition("@")[2] != selected.partition("@")[2]:
        raise DialTargetError("Change the remote host and port in Endpoint first.")
    return target
