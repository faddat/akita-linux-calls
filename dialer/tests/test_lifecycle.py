"""Offline lifecycle tests for the Baresip process/PTY wrapper."""

from __future__ import annotations

import errno
import os
import pathlib
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import backend


class FakeProcess:
    def __init__(self, runtime: "FakeRuntime", master_fd: int):
        self.runtime = runtime
        self.master_fd = master_fd
        self.returncode: int | None = None
        self._done = threading.Event()
        self.terminate_count = 0
        self.kill_count = 0

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self.runtime.force_wait_timeout and self.returncode is None:
            raise subprocess.TimeoutExpired("fake-baresip", timeout)
        if not self._done.wait(timeout):
            raise subprocess.TimeoutExpired("fake-baresip", timeout)
        return int(self.returncode or 0)

    def terminate(self) -> None:
        self.terminate_count += 1
        if not self.runtime.ignore_terminate:
            self.exit(-15)

    def kill(self) -> None:
        self.kill_count += 1
        self.exit(-9)

    def exit(self, code: int = 0) -> None:
        if self.returncode is not None:
            return
        self.returncode = code
        self._done.set()
        self.runtime.read_queues[self.master_fd].put(None)


class FakeRuntime:
    """Substitutes the process, PTY and fd calls without audio or networking."""

    def __init__(self, profile_root: pathlib.Path):
        self.profile_root = profile_root
        self.next_fd = 100
        self.read_queues: dict[int, queue.Queue[bytes | None]] = {}
        self.processes: list[FakeProcess] = []
        self.closed_fds: list[int] = []
        self.writes: list[tuple[int, bytes]] = []
        self.directories: list[pathlib.Path] = []
        self.openpty_error: Exception | None = None
        self.popen_error: Exception | None = None
        self.command_write_error: Exception | None = None
        self.exit_on_start = False
        self.ignore_quit = False
        self.ignore_terminate = False
        self.force_wait_timeout = False
        self.block_first_read = False
        self.first_read_fd: int | None = None
        self.first_read_entered = threading.Event()
        self.release_first_read = threading.Event()
        self._blocked_once = False

    def mkdtemp(self, *, prefix: str) -> str:
        path = pathlib.Path(tempfile.mkdtemp(prefix=prefix, dir=self.profile_root))
        self.directories.append(path)
        return str(path)

    def openpty(self) -> tuple[int, int]:
        if self.openpty_error is not None:
            raise self.openpty_error
        master, slave = self.next_fd, self.next_fd + 1
        self.next_fd += 2
        self.read_queues[master] = queue.Queue()
        if self.first_read_fd is None:
            self.first_read_fd = master
        return master, slave

    def popen(self, _args, *, stdin, stdout, stderr, close_fds):
        if self.popen_error is not None:
            raise self.popen_error
        assert stdin == stdout == stderr
        assert close_fds is True
        process = FakeProcess(self, stdin - 1)
        self.processes.append(process)
        if self.exit_on_start:
            process.exit(1)
        return process

    def read(self, fd: int, _size: int) -> bytes:
        if self.block_first_read and fd == self.first_read_fd and not self._blocked_once:
            self._blocked_once = True
            self.first_read_entered.set()
            self.release_first_read.wait(timeout=3)
            return b"old generation event\n"
        item = self.read_queues[fd].get(timeout=3)
        if item is None:
            raise OSError(errno.EIO, "fake PTY closed")
        return item

    def write(self, fd: int, data: bytes) -> int:
        self.writes.append((fd, data))
        if data == b"q\n" and not self.ignore_quit:
            process = next(item for item in self.processes if item.master_fd == fd)
            process.exit()
        elif self.command_write_error is not None:
            raise self.command_write_error
        return len(data)

    def close_fd(self, fd: int) -> None:
        self.closed_fds.append(fd)

    def install(self):
        fake_os = SimpleNamespace(read=self.read, write=self.write,
                                  close=self.close_fd, chmod=os.chmod)
        fake_pty = SimpleNamespace(openpty=self.openpty)
        fake_subprocess = SimpleNamespace(Popen=self.popen,
                                          TimeoutExpired=subprocess.TimeoutExpired)
        fake_shutil = SimpleNamespace(which=lambda _name: "/fake/baresip",
                                      rmtree=shutil.rmtree)
        fake_tempfile = SimpleNamespace(mkdtemp=self.mkdtemp)
        return (
            mock.patch.object(backend, "os", fake_os),
            mock.patch.object(backend, "pty", fake_pty),
            mock.patch.object(backend, "subprocess", fake_subprocess),
            mock.patch.object(backend, "shutil", fake_shutil),
            mock.patch.object(backend, "tempfile", fake_tempfile),
            mock.patch.object(backend, "time", SimpleNamespace(sleep=lambda _seconds: None)),
        )


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.runtime = FakeRuntime(self.root)
        self.stack = []
        for patcher in self.runtime.install():
            patcher.start()
            self.stack.append(patcher)
        self.lines: list[str] = []
        self.backend = backend.Baresip(self.lines.append)

    def tearDown(self):
        self.runtime.release_first_read.set()
        self.backend.close()
        for patcher in reversed(self.stack):
            patcher.stop()
        self.tmp.cleanup()

    def test_pty_failure_removes_private_profile(self):
        self.runtime.openpty_error = OSError("PTY unavailable")

        with self.assertRaisesRegex(OSError, "PTY unavailable"):
            self.backend.start(auth_user="test-user", auth_pass="secret")

        profile = self.runtime.directories[0]
        self.assertFalse(profile.exists())
        self.assertIsNone(self.backend.process)
        self.assertIsNone(self.backend.directory)
        self.assertEqual(self.runtime.processes, [])

    def test_popen_failure_closes_both_pty_ends_and_removes_auth(self):
        self.runtime.popen_error = OSError("spawn failed")

        with self.assertRaisesRegex(OSError, "spawn failed"):
            self.backend.start(auth_user="test-user", auth_pass="secret")

        profile = self.runtime.directories[0]
        self.assertFalse(profile.exists())
        self.assertEqual(self.runtime.closed_fds, [100, 101])
        self.assertIsNone(self.backend.process)
        self.assertIsNone(self.backend.directory)

    def test_immediate_child_exit_cleans_profile_and_is_restartable(self):
        self.runtime.exit_on_start = True

        with self.assertRaisesRegex(RuntimeError, "exited during startup"):
            self.backend.start(auth_user="test-user", auth_pass="secret")

        self.assertFalse(self.runtime.directories[0].exists())
        self.assertFalse(self.backend.running)
        self.assertIsNone(self.backend.process)
        self.assertIsNone(self.backend._master_fd)
        self.assertIsNone(self.backend.directory)

    def test_reader_thread_start_failure_still_stops_child_and_cleans_profile(self):
        class FailedThread:
            ident = None

            def start(self):
                raise RuntimeError("reader thread unavailable")

            def join(self, timeout=None):
                raise AssertionError("unstarted thread must not be joined")

        with mock.patch.object(backend.threading, "Thread", return_value=FailedThread()):
            with self.assertRaisesRegex(RuntimeError, "reader thread unavailable"):
                self.backend.start(auth_user="test-user", auth_pass="secret")

        self.assertFalse(self.runtime.directories[0].exists())
        self.assertEqual(self.runtime.processes[0].returncode, 0)
        self.assertIsNone(self.backend.process)
        self.assertIsNone(self.backend.directory)

    def test_natural_exit_removes_profile_and_disables_commands(self):
        self.backend.start(auth_user="test-user", auth_pass="secret")
        profile = self.backend.directory
        reader = self.backend._reader
        process = self.runtime.processes[0]
        self.assertIsNotNone(profile)
        self.assertEqual(profile.stat().st_mode & 0o777, 0o700)
        self.assertEqual((profile / "accounts").stat().st_mode & 0o777, 0o600)

        process.exit(1)
        with self.assertRaisesRegex(RuntimeError, "not running"):
            self.backend.answer()
        reader.join(timeout=2)

        self.assertFalse(self.backend.running)
        self.assertIsNone(self.backend.process)
        self.assertIsNone(self.backend._master_fd)
        self.assertIsNone(self.backend.directory)
        self.assertFalse(profile.exists())
        with self.assertRaisesRegex(RuntimeError, "not running"):
            self.backend.answer()

    def test_disconnected_pty_write_is_reported_as_backend_unavailable(self):
        self.backend.start()
        self.runtime.command_write_error = OSError(errno.EIO, "peer disconnected")

        with self.assertRaisesRegex(RuntimeError, "not running"):
            self.backend.hangup()

    def test_rapid_close_is_idempotent_and_restart_uses_fresh_process(self):
        self.backend.start()
        first_profile = self.backend.directory
        self.backend.start()
        self.assertEqual(len(self.runtime.processes), 1)

        self.backend.close()
        self.backend.close()
        self.assertFalse(first_profile.exists())
        self.assertFalse(self.backend.running)

        self.backend.start()
        second_profile = self.backend.directory
        self.assertEqual(len(self.runtime.processes), 2)
        self.backend.dial("sip:1002@127.0.0.1:5062")
        self.assertIn((102, b"/dial sip:1002@127.0.0.1:5062\n"), self.runtime.writes)

        self.backend.close()
        self.assertFalse(second_profile.exists())

    def test_close_escalates_from_quit_to_terminate_then_kill(self):
        self.runtime.ignore_quit = True
        self.runtime.ignore_terminate = True
        self.runtime.force_wait_timeout = True
        self.backend.start()
        profile = self.backend.directory
        process = self.runtime.processes[0]

        self.backend.close()

        self.assertEqual(process.terminate_count, 1)
        self.assertEqual(process.kill_count, 1)
        self.assertEqual(process.returncode, -9)
        self.assertFalse(profile.exists())
        self.assertFalse(self.backend.running)

    def test_late_old_reader_line_is_discarded_after_restart(self):
        self.runtime.block_first_read = True
        self.backend.start()
        old_reader = self.backend._reader
        self.assertTrue(self.runtime.first_read_entered.wait(timeout=1))
        old_profile = self.backend.directory

        self.backend.close()
        self.assertFalse(old_profile.exists())
        self.backend.start()
        self.runtime.release_first_read.set()
        old_reader.join(timeout=2)

        self.assertNotIn("old generation event", self.lines)
        self.assertTrue(self.backend.running)


if __name__ == "__main__":
    unittest.main()
