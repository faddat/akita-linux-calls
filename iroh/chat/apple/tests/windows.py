# SPDX-License-Identifier: GPL-2.0-only
"""Start two isolated Mac chat windows with private storage and crossed pipes."""
from contextlib import ExitStack
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import tempfile
import time


def stop(process):
    if process.poll() is None:
        process.kill()
    process.wait(timeout=5)


def run(executable):
    if sys.platform != "darwin" or not executable.is_absolute():
        raise ValueError
    with ExitStack() as stack:
        homes = [Path(stack.enter_context(tempfile.TemporaryDirectory(dir=executable.parent))).resolve()
                 for _ in range(2)]
        processes = []
        with ExitStack() as files:
            a, b = os.pipe()
            files.callback(os.close, a)
            files.callback(os.close, b)
            c, d = os.pipe()
            files.callback(os.close, c)
            files.callback(os.close, d)
            for home, role, rx, tx in ((homes[0], "first", a, d), (homes[1], "second", c, b)):
                env = dict(PATH=os.defpath, HOME=str(home), CFFIXED_USER_HOME=str(home), TMPDIR=str(home))
                process = subprocess.Popen([executable, role], env=env, cwd=home,
                                           stdin=rx, stdout=tx, stderr=subprocess.DEVNULL)
                stack.callback(stop, process)
                processes.append(process)
        deadline = time.monotonic() + 80
        for process in processes:
            if process.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                raise ValueError
        for home in homes:
            base = home / "Library/Application Support"
            identity = base / "ManjaroMobileChat/identity"
            if (identity.lstat().st_mode != 0o100600 or identity.stat().st_size != 32 or
                    os.path.lexists(base / "ManjaroMobileChatRelay")):
                raise ValueError


def interrupt(*_):
    raise KeyboardInterrupt


if __name__ == "__main__":
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    signal.signal(signal.SIGTERM, interrupt)
    try:
        run(Path(sys.argv[1]))
    except (Exception, KeyboardInterrupt):
        sys.exit("Mac window check failed.")
    print("PASS. Two offscreen Mac windows, decline, reconnect, four receipts and invite rotation.")
