# Offline Internet peer lab

Run two temporary chat helpers and the official Iroh relay inside one fresh
Linux network namespace. Only loopback is available. No n0 account, Internet
connection, physical interface, microphone, desktop or message history is
needed. This fixture exercises the actual consent and session protocol.

## Requirements

Use Linux with unprivileged user and network namespaces, IPv4 and IPv6
loopback and protocol-based policy routing. The runner needs Python 3.11+,
util-linux `unshare`, iproute2, OpenSSL 3 and a trusted, executable
`iroh-relay` 1.7.0 with server support, as used by the
[isolated transport fixture](../../../relay/README.md). Building the separate
helper needs Rust 1.91+ with the locked core dependencies already cached.
The runner loads the adjacent peer and voice test modules and the existing
relay certificate routine from the repository.

## Run from the repository root

```sh
python3 -IB iroh/chat/tests/peer_lab/test_guards.py
lab=$(mktemp -d)
lab=$(cd "$lab" && pwd -P)
python3 -IB iroh/chat/tests/peer_lab/prepare.py "$lab/source"
cargo build --frozen --manifest-path "$lab/source/Cargo.toml" \
    --target-dir "$lab/target" --bin mm-chat-peer-lab --features voice
python3 -IB iroh/chat/tests/peer_lab/run.py \
    "$lab/target/debug/mm-chat-peer-lab" /absolute/path/to/iroh-relay --voice
```

Omit `--features voice` and `--voice` for text only. Use real absolute paths
to the executables. Start as an ordinary user. The runner re-executes in
new user and network namespaces, verifies the root mapping, changed network
namespace and loopback-only interface list, then brings up loopback. It
checks that both UDP families work before the tests and that both are
prohibited for the last session. Rules disappear with the namespace. The
runner uses a private temporary directory for keys and certificates. It
prints fixed progress labels and counts and has a four-minute deadline.
Discard the scratch source and target directory after testing.

## Evidence

* An unrelated CA must prevent registration. The correct test root must
  allow two distinct bootstrap identities. A wrong profile, wrong peer
  acceptance and a decline must produce no new registrations or path events.
* The relay's local admission callback counts full authenticated endpoint
  IDs in memory. Each accepted session needs two new IDs, distinct from
  both bootstrap IDs and every previous session. The first two sessions
  must select direct paths on both ends, with the initiator reversed.
* Denying new registrations exercises the negotiated fallback. The original
  two clients must still exchange messages over the relay. The final
  session allows fresh identities while UDP is prohibited. It must show
  four connected relay clients and a selected relay path on both ends.
* All four sessions require bidirectional Khmer and 4,096-byte messages,
  receipts and clean disconnection. Each relay case also requires measured
  receive and send byte increases at the server. Optional voice checks
  synthetic frame similarity, mute, resume and in-call text.

## Test boundary

`prepare.py` makes a disposable crate outside the checkout. It keeps the
lockfile, changes the binary name, omits the static library and adds a
loopback guard to its entry point. The two builders and invite allowlist
use one fixed HTTPS relay on IPv4 loopback. Each builder trusts only the
ephemeral test CA read from its own working directory. Certificate and
endpoint authentication stay enabled. No app, production build script or
system trust store consumes this copy. Never ship the fixture binary.

This test does not measure carrier NAT traversal, public service availability
or audio hardware quality. It tests separate sessions under controlled
conditions. Run [the handover experiment](HANDOVER.md) to interrupt UDP
during a single conversation or an active synthetic call. The [diskless
ARM64 VM](vm/) can run either suite without a network adapter.
