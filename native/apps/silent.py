# SPDX-License-Identifier: GPL-2.0-only
"""Package the opt-in silent launcher for the full virtual pair only."""
import hashlib
import json
import shlex
import subprocess
from pathlib import Path

from apps import payload, silent_install
from compact.stage import voice_helper

HERE = Path(__file__).resolve().parent
READ = payload.VERIFY["read_file"]


def prepare(binary, digest):
    """Check and hold the exact bytes for both guests before starting QEMU."""
    inputs = payload.inputs({"AKITA_CHAT_BINARY": binary, "AKITA_CHAT_SHA256": digest})
    helper = inputs[payload.EXE]
    voice_helper(helper)
    extra = {"preview_pair.py": payload.SOURCE / "preview_pair.py",
             "voice_fixture.py": payload.SOURCE / "tests/synthetic_app.py",
             "voice_demo.py": payload.NATIVE / "compact/voice_demo.py",
             "full_pair.py": HERE / "full_pair.py",
             "FullCalls.svg": HERE / "FullCalls.svg",
             silent_install.APP.name: HERE / "FullCalls.desktop"}
    files = {"mm-chat": helper}
    for name in silent_install.FILES[1:]:
        files[name] = READ(extra[name], 1 << 20) if name in extra else inputs[payload.LIB / name]
    meta = [[len(data), hashlib.sha256(data).hexdigest()] for data in files.values()]
    source = READ(HERE / "silent_install.py", 32768).decode("utf-8")
    return source, json.dumps(meta, separators=(",", ":")), b"".join(files.values())


def install(ssh, name, bundle):
    peer = {"one": "1", "two": "2"}[name]
    source, meta, body = bundle
    command = shlex.join(["/usr/bin/python3", "-IB", "-c", source, peer, meta])
    try:
        result = ssh(name, [command], input=body, timeout=75)
        if result.returncode == 0 and result.stdout == silent_install.OK:
            return
    except (OSError, subprocess.SubprocessError):
        pass
    raise RuntimeError(f"Phone {name} refused the silent preview") from None
