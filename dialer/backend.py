"""Small Baresip process wrapper; no control server or implicit dial action."""

from __future__ import annotations

import os
import pathlib
import pty
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Callable

ANSI_ESCAPE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")


def make_config(
    directory: pathlib.Path, *, bind_host: str = "127.0.0.1",
    server_host: str = "127.0.0.1", server_port: int = 5062,
    account_user: str = "akita-test", auth_user: str = "", auth_pass: str = "",
    lab_mode: bool = False,
) -> None:
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    (directory / "config").write_text(
        "\n".join([
            "module_path             /usr/lib/baresip/modules",
            "module                  stdio.so",
            "module                  uuid.so",
            "module                  alsa.so",
            "module                  g711.so",
            "module                  opus.so",
            "module_app              account.so",
            "module_app              menu.so",
            f"sip_listen              {bind_host}:5060",
            "audio_player            alsa,default",
            "audio_source            alsa,default",
            "audio_alert             alsa,default",
            f"audio_srate             {'8000' if lab_mode else '8000-48000'}",
            "audio_channels          1-2",
            "audio_level             yes",
            "rtcp_enable             yes",
            "",
        ]), encoding="utf-8")
    # A credential-free, unregistered local identity lets Baresip build direct
    # test calls and receive an incoming test call without a user config file.
    account_domain = server_host if auth_user else bind_host
    account = f"<sip:{account_user}@{account_domain}>"
    if auth_user:
        account += f";auth_user={auth_user};auth_pass={auth_pass};outbound=sip:{server_host}:{server_port};regint=300"
    else:
        account += ";regint=0"
    if lab_mode:
        account += ";audio_codecs=PCMU/8000/1"
    (directory / "accounts").write_text(account + "\n", encoding="utf-8")
    os.chmod(directory / "config", 0o600)
    os.chmod(directory / "accounts", 0o600)


class Baresip:
    def __init__(self, on_line: Callable[[str], None], executable: str = "baresip"):
        self.on_line = on_line
        self.executable = executable
        self.process: subprocess.Popen[str] | None = None
        self.directory: pathlib.Path | None = None
        self._master_fd: int | None = None
        self._lock = threading.Lock()
        self._reader: threading.Thread | None = None

    @property
    def running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self, *, bind_host: str = "127.0.0.1", server_host: str = "127.0.0.1",
              server_port: int = 5062, account_user: str = "akita-test",
              auth_user: str = "", auth_pass: str = "", lab_mode: bool = False) -> None:
        if self.running:
            return
        binary = shutil.which(self.executable)
        if not binary:
            raise RuntimeError("Baresip is missing. Install the baresip package first.")
        self.directory = pathlib.Path(tempfile.mkdtemp(prefix="akita-dialer-"))
        os.chmod(self.directory, 0o700)
        make_config(self.directory, bind_host=bind_host, server_host=server_host,
                    server_port=server_port, account_user=account_user,
                    auth_user=auth_user, auth_pass=auth_pass, lab_mode=lab_mode)
        master_fd, slave_fd = pty.openpty()
        try:
            self.process = subprocess.Popen(
                [binary, "-f", str(self.directory), "-n", bind_host], stdin=slave_fd,
                stdout=slave_fd, stderr=slave_fd, close_fds=True,
            )
        except Exception:
            os.close(master_fd)
            shutil.rmtree(self.directory, ignore_errors=True)
            self.directory = None
            raise
        finally:
            os.close(slave_fd)
        self._master_fd = master_fd
        self._reader = threading.Thread(target=self._read_lines, daemon=True)
        self._reader.start()
        time.sleep(0.2)
        if not self.running:
            raise RuntimeError("Baresip exited during startup; check its installed audio and codec modules.")

    def _read_lines(self) -> None:
        assert self._master_fd is not None
        pending = b""
        while self.process is not None:
            try:
                data = os.read(self._master_fd, 4096)
            except OSError:
                break
            if not data:
                break
            pending += data
            while b"\n" in pending:
                raw, pending = pending.split(b"\n", 1)
                self.on_line(raw.decode("utf-8", errors="replace").rstrip("\r"))
        if pending:
            self.on_line(pending.decode("utf-8", errors="replace").rstrip("\r"))

    def command(self, command: str) -> None:
        if not self.running or self._master_fd is None:
            raise RuntimeError("Baresip is not running.")
        with self._lock:
            os.write(self._master_fd, (command + "\n").encode("utf-8"))

    def dial(self, uri: str) -> None:
        self.command(f"/dial {uri}")

    def answer(self) -> None:
        self.command("/accept")

    def hangup(self) -> None:
        self.command("/hangup")

    def close(self) -> None:
        process, self.process = self.process, None
        if process and process.poll() is None:
            try:
                if self._master_fd is not None:
                    os.write(self._master_fd, b"q\n")
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        if self.directory:
            shutil.rmtree(self.directory, ignore_errors=True)
            self.directory = None
        if self._master_fd is not None:
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            self._master_fd = None


def classify_line(line: str) -> str | None:
    """Return a coarse call state from Baresip's human-readable stdio output."""
    low = ANSI_ESCAPE.sub("", line).strip().lower()
    if low.startswith("menu ") or low.startswith("menu:"):
        return None
    if re.search(r"incoming call from:\s*sip:", low) or re.search(
        r"^\s*call:\s*(incoming|received|offered|invite).*sip:", low
    ):
        return "incoming"
    if re.search(r"\bcall answered:\s*sip:", low) or re.search(
        r"\bcall established:\s*sip:", low
    ) or re.search(r"^\s*call:\s*(audio )?(established|connected)\b", low):
        return "active"
    if (re.search(r"\bcall with sip:.*\bterminated\b", low)
            or re.search(r"^call:\s*(closed|terminated|ended)\b", low)
            or re.search(r"^sip:\S+:\s*session closed:", low)
            or re.search(r"^call:\s*rejecting incoming call from sip:", low)):
        return "idle"
    if re.search(r"\bcall with sip:.*\bring(?:ing)?\b", low) or re.search(
        r"^\s*call:\s*sip progress:\s*180\s+ringing\b", low
    ):
        return "ringing"
    return None


def peer_summary(value: str) -> str:
    """Return only a short SIP user label; never expose a raw Baresip line."""
    cleaned = ANSI_ESCAPE.sub("", value)
    matches = re.findall(r"sip:([A-Za-z0-9_.*-]{1,32})@", cleaned, re.IGNORECASE)
    if matches:
        return "Peer " + matches[-1]
    return "SIP call"
