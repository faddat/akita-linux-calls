#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Build just the test class for Android 35 without creating another APK."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

CHAT = Path(__file__).resolve().parents[2]


def build(out):
    sdk = Path(os.environ["ANDROID_HOME"]).resolve(strict=True)
    out.mkdir(mode=0o700)
    jar = out / "art-peer.jar"
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        work = Path(tmp)
        classes = work / "classes"
        classes.mkdir()
        env = {
            "PATH": os.environ["PATH"],
            "HOME": tmp, "TMPDIR": tmp, "ANDROID_USER_HOME": tmp,
            "JAVA_TOOL_OPTIONS": f"-Duser.home={tmp} -Djava.io.tmpdir={tmp}",
        }
        if "JAVA_HOME" in os.environ:
            env["JAVA_HOME"] = os.environ["JAVA_HOME"]
        flags = dict(cwd=work, env=env, check=True, timeout=90, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run([
            "javac", "--release", "11", "-proc:none", "-encoding", "UTF-8",
            "-d", classes, CHAT / "android/src/org/manjaro/mobile/chat/Bridge.java",
            CHAT / "tests/bridge/JavaPeer.java",
        ], **flags)
        # Bridge is a compile-time dependency only. The VM must find it in app.apk.
        subprocess.run([
            sdk / "build-tools/36.0.0/d8", "--min-api", "35",
            "--lib", sdk / "platforms/android-36/android.jar", "--output", jar,
            classes / "org/manjaro/mobile/chat/JavaPeer.class",
        ], **flags)
    jar.chmod(0o400)
    with zipfile.ZipFile(jar) as archive:
        if archive.namelist() != ["classes.dex"]:
            raise ValueError
        dex = archive.read("classes.dex")
    if int.from_bytes(dex[96:100], "little") != 1:
        raise ValueError
    print("PASS single fixture class, DEX SHA-256", hashlib.sha256(dex).hexdigest())


if __name__ == "__main__":
    os.umask(0o077)
    if len(sys.argv) != 2:
        sys.exit("Usage: build.py NEW_OUTPUT_DIRECTORY")
    try:
        build(Path(sys.argv[1]).resolve())
    except (Exception, KeyboardInterrupt) as exc:
        sys.exit(f"FAIL building ART fixture ({type(exc).__name__})")
