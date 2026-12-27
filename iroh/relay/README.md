# Isolated HTTPS relay test

This test exercises Iroh's relay path when direct UDP is unavailable. It runs
two helper processes and the official Iroh relay in one disposable Linux
network namespace with only loopback. It uses fresh identities, a temporary
TLS certificate and synthetic data. No microphone, physical interface, public
relay, DNS lookup or external peer is needed for the test.

## Build on Linux

Start in `iroh/relay` with Rust 1.91 or newer, Python 3.10 or newer, OpenSSL 3,
`iproute2` and `unshare` from util-linux. The kernel must support unprivileged
user and network namespaces and IP protocol policy routing. Cargo may need
registry access to fetch build dependencies.

```sh
here=$PWD
lab=$(mktemp -d)
export CARGO_TARGET_DIR="$lab/target"

cargo build --locked --release --manifest-path ../transport/Cargo.toml
python3 prepare_client.py "$lab/client"
cargo build --locked --release --manifest-path "$lab/client/Cargo.toml" \
    --bin akita-iroh-relay-test
cargo install --root "$lab" --locked --version '=1.7.0' \
    --features server --bin iroh-relay iroh-relay

(cd "$lab" && "$here/run.sh" \
    "$CARGO_TARGET_DIR/release/akita-iroh" \
    "$CARGO_TARGET_DIR/release/akita-iroh-relay-test" \
    "$lab/bin/iroh-relay")
```

The three executables may also be cross-compiled for the guest. Keep
`relay/run.sh`, `relay/fallback.py` and the existing
`transport/tests/loopback.py` in the same relative layout. Run `run.sh` as an
ordinary user from a writable scratch directory. The script stops if it cannot
create a private namespace. All routing changes occur inside it. The temporary
keys and certificates are removed on normal exit or a test assertion failure.

## What the checks establish

1. Run the direct loopback suite using the shipping helper. Then prohibit
   IPv4 UDP in the namespace and verify that an independent UDP send fails.
   Both endpoints bind only IPv4 loopback. TCP remains available.
2. Confirm a direct dial fails and relay traffic counters stay at zero. An
   explicit relay URL makes the shipping helper contact the local server, but
   its embedded roots reject the private CA.
3. Repeat with a test helper using an unrelated test CA. Check that the
   relay accepts no clients. Then select the actual issuing CA. Check that
   even two clients admitted by the relay cannot establish a session if the
   receiving controller pinned a different caller ID.
4. Exercise both an unreachable direct address plus relay, and a relay URL
   without a direct address. The server only admits the two generated IDs and
   requires protocol v3. For each case, verify call, answer, ping, pong, hangup,
   reverse dial and decline. Send 16 synthetic 512-byte payloads per direction.
   Check each payload and verify that relay receive and forward counters both
   increase by at least the payload size during each direction.

Iroh uses embedded public roots by default. `prepare_client.py` makes a
disposable copy of the locked transport and inserts an explicit
[`CaTlsConfig::custom_roots`](https://docs.rs/iroh/1.7.0/iroh/tls/struct.CaTlsConfig.html#method.custom_roots)
configuration plus loopback address guards. This build accepts only the test
CA for relay TLS and retains certificate and peer-ID verification. Keep
`akita-iroh-relay-test` out of guest images. The production source, root store,
CLI and default relay settings stay unchanged.

This covers the blocked-UDP condition behind some NATs and firewalls. It does
not measure behavior across actual NAT devices, carrier networks, physical
phones, or a transition from a working direct path during an active call.
