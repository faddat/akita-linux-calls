# SPDX-License-Identifier: GPL-2.0-only
"""Provision guest-owned ephemeral TLS identities for the private QEMU lab."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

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

GENERATE = GUARD + r"""
case "$id" in 1|2) ;; *) exit 1 ;; esac
d=/run/akita-tls
test ! -e "$d" && test ! -L "$d"
mkdir -m 700 "$d"
chown handset:handset "$d"
trap 'rm -f "$d/.self.key"' EXIT
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -sha256 -days 1 -nodes \
  -subj "/CN=10.77.0.$id" \
  -addext "subjectAltName=IP:10.77.0.$id" \
  -addext "basicConstraints=critical,CA:FALSE" \
  -addext "keyUsage=critical,digitalSignature" \
  -addext "extendedKeyUsage=serverAuth" \
  -keyout "$d/.self.key" -out "$d/self.crt" >/dev/null 2>&1
cat "$d/self.crt" "$d/.self.key" >"$d/self.pem"
rm "$d/.self.key"
chown handset:handset "$d/self.crt" "$d/self.pem"
chmod 600 "$d/self.crt" "$d/self.pem"
test "$(stat -c %a "$d")" = 700
test "$(stat -c %u "$d")" = "$(id -u handset)"
test "$(stat -c %a "$d/self.crt")" = 600
test "$(stat -c %a "$d/self.pem")" = 600
test "$(stat -c %u "$d/self.crt")" = "$(id -u handset)"
test "$(stat -c %u "$d/self.pem")" = "$(id -u handset)"
cat "$d/self.crt"
"""

INSTALL_PEER = GUARD + r"""
case "$id" in 1) peer=2 ;; 2) peer=1 ;; *) exit 1 ;; esac
d=/run/akita-tls
test -d "$d" && test ! -L "$d"
test "$(stat -c %a "$d")" = 700
test "$(stat -c %u "$d")" = "$(id -u handset)"
test ! -e "$d/peer.crt" && test ! -L "$d/peer.crt"
test ! -e "$d/.peer.crt" && test ! -L "$d/.peer.crt"
trap 'rm -f "$d/.peer.crt"' EXIT
cat >"$d/.peer.crt"
chown handset:handset "$d/.peer.crt"
chmod 600 "$d/.peer.crt"
test "$(stat -c %a "$d/.peer.crt")" = 600
test "$(stat -c %u "$d/.peer.crt")" = "$(id -u handset)"
for attempt in 1 2 3 4; do
  if openssl verify -purpose sslserver -verify_ip "10.77.0.$peer" \
       -CAfile "$d/.peer.crt" "$d/.peer.crt" >/dev/null 2>&1; then
    break
  fi
  test "$attempt" -lt 4 || exit 1
  sleep 0.5
done
mv "$d/.peer.crt" "$d/peer.crt"
echo AKITA_TLS_PEER_READY
"""


def verify_certificate(certificate, address, openssl=None):
    """Verify a self-signed leaf for its exact lab IP and TLS server use."""
    if not isinstance(certificate, bytes) or not certificate.startswith(b"-----BEGIN CERTIFICATE-----\n"):
        raise ValueError("Guest did not return one PEM certificate")
    if certificate.count(b"-----BEGIN CERTIFICATE-----") != 1 or b"PRIVATE KEY" in certificate:
        raise ValueError("Guest returned unexpected certificate data")
    executable = openssl or shutil.which("openssl")
    if not executable:
        raise RuntimeError("OpenSSL is required to verify private lab peer certificates")
    with tempfile.TemporaryDirectory(prefix="akita-virtual-tls-") as directory:
        path = Path(directory) / "peer.crt"
        path.write_bytes(certificate)
        path.chmod(0o600)
        # HVF's virtual RTC can be a fraction of a second ahead of the
        # host. Wait for notBefore without weakening any certificate check.
        for attempt in range(4):
            result = subprocess.run(
                [executable, "verify", "-purpose", "sslserver", "-verify_ip", address,
                 "-CAfile", os.fspath(path), os.fspath(path)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
            )
            if (result.returncode == 0 or attempt == 3
                    or b"certificate is not yet valid" not in result.stderr.lower()):
                break
            time.sleep(0.5)
    if result.returncode:
        raise ValueError(f"Guest certificate failed IP and server-purpose verification for {address}")


def _ssh(ssh, guest, guest_id, command, *, input_data=b""):
    result = ssh(guest, [f"id={guest_id}\n" + command], input=input_data, timeout=30)
    if result.returncode:
        raise RuntimeError("Private TLS provisioning failed in a guarded guest")
    return result.stdout


def provision(ssh):
    """Generate identities in both guests, then exchange and verify public leaves."""
    certificates = {}
    for guest_id, guest in ((1, "one"), (2, "two")):
        certificate = _ssh(ssh, guest, guest_id, GENERATE)
        verify_certificate(certificate, f"10.77.0.{guest_id}")
        certificates[guest_id] = certificate

    if certificates[1] == certificates[2]:
        raise RuntimeError("Guests returned duplicate TLS certificates")

    for guest_id, guest in ((1, "one"), (2, "two")):
        peer_id = 3 - guest_id
        result = ssh(
            guest, [f"id={guest_id}\n" + INSTALL_PEER],
            input=certificates[peer_id], timeout=30,
        )
        if result.returncode or result.stdout.strip() != b"AKITA_TLS_PEER_READY":
            raise RuntimeError("Private peer certificate installation failed")

    print("Guest-owned TLS certificates generated and pinned across the private lab.", flush=True)
