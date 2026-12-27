# Build the ARM64 Linux transport on Apple Silicon

Use the macOS command line tools, Bash, Cargo and Rust 1.98.1 for
`aarch64-apple-darwin`. Run the build from the repository root with a dedicated
scratch directory outside the source tree. Reuse it for incremental builds.

```sh
work=$(mktemp -d)
./iroh/build/build.sh "$work"
file "$work/akita-iroh"
```

The first build downloads Rust's Linux musl standard library and Zig 0.15.2
from their distribution sites and verifies both SHA-256 digests. Cargo fetches
the dependencies in [Cargo.lock](../transport/Cargo.lock). The script keeps
the target library, Zig, Cargo cache and build output under `$work`. It leaves
the installed Rust targets unchanged. Set `JOBS` to adjust the default of six
parallel build jobs. For a cached rebuild, run
`CARGO_NET_OFFLINE=true ./iroh/build/build.sh "$work"`.

Zig supplies the target C compiler, headers and archiver. Rust's bundled LLD
links a stripped static `aarch64-unknown-linux-musl` executable. Copy only
`$work/akita-iroh` to the Linux guest for the transport. The calling client
has its own runtime dependencies.

## Test in an ARM64 Linux guest

Copy [smoke.py](smoke.py) beside the executable. The test needs Python 3 and
GNU readelf. Run it in a private writable directory.

```sh
chmod 700 akita-iroh
TMPDIR="$PWD" python3 smoke.py ./akita-iroh
```

This checks the ELF architecture, absence of an interpreter and shared-library
dependencies, creation of a 32-byte mode-0600 key, public ID format, and refusal
to overwrite the key. It removes the temporary identity and opens no sockets.
This test covers startup and identity handling only.

For the transport test, copy [loopback.py](../transport/tests/loopback.py)
into the same directory. It uses temporary keys and UDP on 127.0.0.1 to
exercise peer rejection, canceled dials, call control, datagrams and redial.

```sh
TMPDIR="$PWD" python3 loopback.py ./akita-iroh
```

These tests use no microphone or real peers. They do not establish that audio
works between separate machines.
