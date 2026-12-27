# SPDX-License-Identifier: GPL-2.0-only
"""Stage a two-account registrar in guest RAM, on the private virtual LAN only."""
import hashlib
import io
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat
import tarfile

MODULES = ("sl maxfwd tm rr pv textops siputils auth db_sqlite auth_db usrloc registrar xlog").split()
EXECUTABLES = {"ld-linux-aarch64.so.1", "usr/sbin/kamailio"}
PAYLOADS = EXECUTABLES | {
    "libc.so.6", "libm.so.6", "libsqlite3.so.0",
    *(f"usr/lib/aarch64-linux-gnu/kamailio/modules/{name}.so" for name in MODULES),
}
# Supplied as a fixed shell command. No credentials in arguments, environment or logs.
GUARD = r"""
set -eu
umask 077
test "$(tr -d '\000' </proc/device-tree/compatible)" = linux,dummy-virt
grep -qw 'akita.lab=virt' /proc/cmdline
grep -qw "akita.peer=$id" /proc/cmdline
grep -Fxq 'virt eth0 10.0.2.15' /run/akita/transport
test "$(findmnt -n -o FSTYPE --mountpoint /run)" = tmpfs
test "$(cat /sys/class/net/eth1/address)" = "52:54:00:aa:77:0$id"
test -z "$(ip route show default)"
test -z "$(ip -6 route show default)"
ip -4 -o addr show dev eth1 | grep -Fq " 10.77.0.$id/24 "
test "$(id -u handset)" = 1000
"""
INSTALL = GUARD + r"""
test "$id" = 1
mkdir -m 700 /run/pbx-test
cd /run/pbx-test
tar -xf -
ip address add 10.77.0.3/24 dev eth1
chown -R nobody:nobody /run/pbx-test
systemd-run --quiet --collect --unit=akita-pbx-virtual --working-directory=/run/pbx-test \
  --uid=nobody --property=RuntimeDirectory=kamailio --property=NoNewPrivileges=yes \
  --property=PrivateTmp=yes --property=ProtectSystem=strict \
  --property=ReadWritePaths=/run/pbx-test --property=ProtectHome=yes \
  /run/pbx-test/ld-linux-aarch64.so.1 --inhibit-cache --library-path /run/pbx-test \
  /run/pbx-test/usr/sbin/kamailio -DD -E -e -f /run/pbx-test/kamailio.cfg
for attempt in {1..40}; do
  if systemctl is-active --quiet akita-pbx-virtual.service && ss -lun | grep -Fq '10.77.0.3:5060 '; then
    echo AKITA_PBX_READY
    exit 0
  fi
  sleep 0.15
done
exit 1
"""
ACCOUNT = GUARD + r"""
d=/run/akita-pbx-account
mkdir -m 700 "$d"
cat >"$d/100$id"
test "$(wc -c <"$d/100$id")" = 32
chmod 0400 "$d/100$id"
chown -R handset:handset "$d"
echo AKITA_PBX_ACCOUNT
"""


def load_kit(folder):
    folder = Path(folder).absolute()
    if folder.is_symlink() or not folder.is_dir() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise ValueError("Use your own private directory produced by pack-pbx.sh")
    records = {}
    for path in folder.rglob("*"):
        info = path.lstat()
        if path.is_symlink() or info.st_uid != os.getuid():
            raise ValueError("Unexpected link or owner in the PBX kit")
        if stat.S_ISDIR(info.st_mode):
            continue
        name = path.relative_to(folder).as_posix()
        if (name not in PAYLOADS | {"SHA256SUMS"} or not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1 or info.st_mode & 0o077 or not 0 < info.st_size <= 16 * 1024**2):
            raise ValueError("Unexpected or nonprivate file in the PBX kit")
        records[name] = path.read_bytes()
    if records.keys() != PAYLOADS | {"SHA256SUMS"}:
        raise ValueError("Incomplete PBX kit")
    manifest = records.pop("SHA256SUMS").decode("ascii").splitlines()
    expected = [hashlib.sha256(records[p]).hexdigest() + "  " + p for p in sorted(PAYLOADS)]
    if manifest != expected:
        raise ValueError("The PBX kit does not match its manifest")
    return records


def database(passwords):
    if not hasattr(sqlite3.Connection, "serialize"):
        raise RuntimeError("The optional virtual PBX needs Python 3.11+ with SQLite serialization")
    db = sqlite3.connect(":memory:")
    try:
        db.execute("""CREATE TABLE subscriber (
          id INTEGER PRIMARY KEY, username TEXT NOT NULL, domain TEXT NOT NULL,
          password TEXT NOT NULL, ha1 TEXT NOT NULL DEFAULT '', ha1b TEXT NOT NULL DEFAULT '',
          UNIQUE(username,domain))""")
        db.executemany("INSERT INTO subscriber(username,domain,password) VALUES(?, '10.77.0.3', ?)",
                       [(f"100{n}", password) for n, password in enumerate(passwords, 1)])
        db.commit()
        return db.serialize()
    finally:
        db.close()


def archive(kit, passwords):
    if kit.keys() != PAYLOADS or len(passwords) != 2 or not all(re.fullmatch("[a-f0-9]{32}", p) for p in passwords):
        raise ValueError("Expected a private PBX runtime and two one-run credentials")
    config = Path(__file__).with_name("virtual-pbx.cfg").read_bytes()
    data = io.BytesIO()
    with tarfile.open(mode="w", fileobj=data) as bundle:
        for name, contents in {**kit, "kamailio.cfg": config, "auth.sqlite": database(passwords)}.items():
            item = tarfile.TarInfo(name)
            item.size = len(contents)
            item.mode = 0o700 if name in EXECUTABLES else 0o600
            bundle.addfile(item, io.BytesIO(contents))
    return data.getvalue()


def provision(kit, ssh):
    passwords = (secrets.token_hex(16), secrets.token_hex(16))
    server = ssh("one", ["id=1\n" + INSTALL], input=archive(kit, passwords), timeout=30)
    if server.returncode or server.stdout.strip() != b"AKITA_PBX_READY":
        raise RuntimeError("Virtual PBX startup failed. Inspect the guest's akita-pbx-virtual.service.")
    for n, name in enumerate(("one", "two"), 1):
        result = ssh(name, [f"id={n}\n" + ACCOUNT], input=passwords[n-1].encode("ascii"), timeout=10)
        if result.returncode or result.stdout.strip() != b"AKITA_PBX_ACCOUNT":
            raise RuntimeError("Virtual SIP account setup failed")
    print("Private Kamailio server started in guest RAM with two temporary accounts.", flush=True)
