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
    lab_mode: bool = False, low_data: bool = False, lab_tls: bool = False,
) -> None:
    tls_options = []
    if lab_tls:
        pair = {"10.77.0.1": ("10.77.0.2", "1001"), "10.77.0.2": ("10.77.0.1", "1002")}
        if (not lab_mode or auth_user or auth_pass or server_port != 5061
                or pair.get(bind_host) != (server_host, account_user)):
            raise ValueError("TLS test mode requires the isolated direct guest pair")
        tls_options = [
            "module                  dtls_srtp.so",
            "sip_transports          tls",
            "sip_trans_def           tls",
            "sip_verify_server       yes",
            "sip_cafile              /run/akita-tls/peer.crt",
            "sip_certificate         /run/akita-tls/self.pem",
        ]
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    rate = "48000" if low_data else "8000" if lab_mode else "8000-48000"
    opus_options = [
        "opus_bitrate            16000",
        "opus_application        voip",
        "opus_complexity         8",
        "opus_cbr                yes",
        "opus_stereo             no",
        "opus_sprop_stereo       no",
    ] if low_data else []
    (directory / "config").write_text(
        "\n".join([
            "module_path             /usr/lib/baresip/modules",
            "module                  stdio.so",
            "module                  uuid.so",
            "module                  alsa.so",
            *([] if low_data else ["module                  g711.so"]),
            "module                  opus.so",
            *tls_options,
            "module_app              account.so",
            "module_app              menu.so",
            f"sip_listen              {bind_host}:5060",
            "audio_player            alsa,default",
            "audio_source            alsa,default",
            "audio_alert             alsa,default",
            f"audio_srate             {rate}",
            f"audio_channels          {'1' if low_data else '1-2'}",
            *opus_options,
            "audio_level             yes",
            "rtcp_enable             yes",
            "",
        ]), encoding="utf-8")
    # A credential-free, unregistered local identity lets Baresip build direct
    # test calls and receive an incoming test call without a user config file.
    account_domain = server_host if auth_user else bind_host
    transport = ";transport=tls" if lab_tls else ""
    account = f"<sip:{account_user}@{account_domain}{transport}>"
    if auth_user:
        account += f";auth_user={auth_user};auth_pass={auth_pass};outbound=sip:{server_host}:{server_port};regint=300"
    else:
        account += ";regint=0"
    if lab_tls:
        account += ";mediaenc=dtls_srtp"
    if low_data:
        # Opus SDP uses a two-channel RTP mapping even for mono speech.
        account += ";audio_codecs=opus/48000/2"
    elif lab_mode:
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
        self._lifecycle_lock = threading.RLock()
        self._state_lock = threading.RLock()
        self._lock = threading.Lock()
        self._reader: threading.Thread | None = None
        self._generation = 0

    @property
    def running(self) -> bool:
        with self._state_lock:
            return self.process is not None and self.process.poll() is None

    def start(self, *, bind_host: str = "127.0.0.1", server_host: str = "127.0.0.1",
              server_port: int = 5062, account_user: str = "akita-test",
              auth_user: str = "", auth_pass: str = "", lab_mode: bool = False,
              low_data: bool = False, lab_tls: bool = False) -> None:
        with self._lifecycle_lock:
            if self.running:
                return
            self._shutdown_handles(*self._take_state())

            binary = shutil.which(self.executable)
            if not binary:
                raise RuntimeError("Baresip is missing. Install the baresip package first.")

            directory: pathlib.Path | None = None
            master_fd: int | None = None
            slave_fd: int | None = None
            process: subprocess.Popen[str] | None = None
            try:
                directory = pathlib.Path(tempfile.mkdtemp(prefix="akita-dialer-"))
                os.chmod(directory, 0o700)
                make_config(directory, bind_host=bind_host, server_host=server_host,
                            server_port=server_port, account_user=account_user,
                            auth_user=auth_user, auth_pass=auth_pass, lab_mode=lab_mode,
                            low_data=low_data, lab_tls=lab_tls)
                master_fd, slave_fd = pty.openpty()
                process = subprocess.Popen(
                    # Trace only anonymous fixed virtual peers. The UI emits
                    # allowlisted status events, never a SIP transcript.
                    [binary, *(["-s"] if lab_tls else []), "-f", str(directory), "-n", bind_host], stdin=slave_fd,
                    stdout=slave_fd, stderr=slave_fd, close_fds=True,
                )
            except BaseException:
                self._safe_close(master_fd)
                self._safe_close(slave_fd)
                if directory is not None:
                    shutil.rmtree(directory, ignore_errors=True)
                raise
            else:
                self._safe_close(slave_fd)

            try:
                with self._state_lock:
                    self._generation += 1
                    generation = self._generation
                    self.process = process
                    self.directory = directory
                    self._master_fd = master_fd
                    reader = threading.Thread(
                        target=self._read_lines, args=(process, master_fd, generation), daemon=True
                    )
                    self._reader = reader
                reader.start()
            except BaseException:
                self._shutdown_handles(*self._take_state(process))
                raise

            time.sleep(0.2)
            if process.poll() is not None:
                self._shutdown_handles(*self._take_state(process))
                if reader is not threading.current_thread():
                    reader.join(timeout=1)
                # The reader may have observed EOF and detached state just
                # before this startup check. Repeating rmtree closes that
                # cleanup race while this lifecycle lock excludes a restart.
                shutil.rmtree(directory, ignore_errors=True)
                raise RuntimeError(
                    "Baresip exited during startup; check its installed audio and codec modules."
                )

    def _read_lines(
        self, process: subprocess.Popen[str], master_fd: int, generation: int
    ) -> None:
        pending = b""
        try:
            while self._is_current(process, generation):
                try:
                    data = os.read(master_fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                pending += data
                while b"\n" in pending:
                    raw, pending = pending.split(b"\n", 1)
                    if not self._emit_line(process, generation,
                                           raw.decode("utf-8", errors="replace").rstrip("\r")):
                        return
            if pending:
                self._emit_line(process, generation,
                                pending.decode("utf-8", errors="replace").rstrip("\r"))
        finally:
            self._reader_finished(process, master_fd, generation)

    def _is_current(self, process: subprocess.Popen[str], generation: int) -> bool:
        with self._state_lock:
            return self._generation == generation and self.process is process

    def _emit_line(
        self, process: subprocess.Popen[str], generation: int, line: str
    ) -> bool:
        # Serialize callback delivery with generation changes. The UI callback
        # only queues work, so a restart cannot admit a late old-process line.
        with self._state_lock:
            if self._generation != generation or self.process is not process:
                return False
            self.on_line(line)
            return True

    def _reader_finished(
        self, process: subprocess.Popen[str], master_fd: int, generation: int
    ) -> None:
        with self._state_lock:
            if self._generation != generation or self.process is not process:
                return
            handles = self._take_state(process)
        self._shutdown_handles(*handles)

    def _take_state(
        self, expected: subprocess.Popen[str] | None = None
    ) -> tuple[subprocess.Popen[str] | None, int | None, pathlib.Path | None,
               threading.Thread | None]:
        with self._state_lock:
            if expected is not None and self.process is not expected:
                return None, None, None, None
            process, master_fd, directory, reader = (
                self.process, self._master_fd, self.directory, self._reader
            )
            self._generation += 1
            self.process = None
            self._master_fd = None
            self.directory = None
            self._reader = None
            return process, master_fd, directory, reader

    @staticmethod
    def _safe_close(fd: int | None) -> None:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass

    def _shutdown_handles(
        self, process: subprocess.Popen[str] | None, master_fd: int | None,
        directory: pathlib.Path | None, reader: threading.Thread | None,
    ) -> None:
        try:
            if process is not None and process.poll() is None:
                try:
                    if master_fd is not None:
                        os.write(master_fd, b"q\n")
                    process.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        process.terminate()
                    except OSError:
                        pass
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        try:
                            process.kill()
                        except OSError:
                            pass
                        process.wait()
        finally:
            self._safe_close(master_fd)
            try:
                if (reader is not None and reader.ident is not None
                        and reader is not threading.current_thread()):
                    reader.join(timeout=1)
            finally:
                if directory is not None:
                    shutil.rmtree(directory, ignore_errors=True)

    def command(self, command: str) -> None:
        with self._lifecycle_lock:
            with self._state_lock:
                if self.process is None or self.process.poll() is not None or self._master_fd is None:
                    raise RuntimeError("Baresip is not running.")
                with self._lock:
                    try:
                        os.write(self._master_fd, (command + "\n").encode("utf-8"))
                    except OSError as exc:
                        raise RuntimeError("Baresip is not running.") from exc

    def dial(self, uri: str) -> None:
        self.command(f"/dial {uri}")

    def answer(self) -> None:
        self.command("/accept")

    def hangup(self) -> None:
        self.command("/hangup")

    def close(self) -> None:
        with self._lifecycle_lock:
            self._shutdown_handles(*self._take_state())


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
