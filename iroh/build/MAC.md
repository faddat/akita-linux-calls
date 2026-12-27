# Native macOS Iroh helper, offline

This optional build uses the socket-free route monitor shipped in
`netwatch` 0.20.3. The default [transport](../transport/) and
[Linux ARM64 build](README.md) keep their original dependencies.

## Build

Use an installed native macOS Rust toolchain (Rust 1.91 or newer), the
macOS command line tools and Python 3.12 or newer. The current Cargo home
must already contain the crates.io sparse index and the original `.crate`
archives for the locked macOS dependencies, including `netwatch-0.20.3.crate`.
The script checks `$CARGO_HOME` or defaults to `~/.cargo`. An unpacked copy
under `registry/src` alone is insufficient.

From the repository root, use a private output directory outside the checkout.

```sh
out=$(mktemp -d)
python3 iroh/build/build-mac.py "$out"
file "$out/akita-iroh"
```

The script runs Cargo build and transport unit tests with `--locked`,
`--offline`, `--release` and two jobs. The tests exercise the command parser
and relay URL policy without starting a peer or binding a network port.
Only after both commands succeed does the script publish `$out/akita-iroh`
and print its SHA-256. It refuses to overwrite an existing helper. The
temporary Cargo home, source copies and target directory are removed when
the build exits. A missing cache entry causes an offline failure.

Keep the executable private. Rust diagnostics can embed local build and
toolchain paths, even in a stripped release build. The printed digest
identifies one build and may differ across workspaces.

## What changes

The locked crate has no Cargo feature for selecting its fallback on macOS.
The recipe checks the lock entry and verifies the cached archive against
`e3e277344dc7e07c1e91ed254bf5cbc944feb2ab523caa9a7067de21ac6a0c18`
before unpacking it in the private workspace. It copies the crate's
`src/netmon/noop.rs` over `src/netmon/bsd.rs` there. The temporary Cargo
manifest selects this local package. Its lock entry loses exactly the
registry source and checksum lines because it now refers to a local path.
The rest of the lockfile and all transport code stay unchanged. A different
netwatch version or digest requires a new review.

The fallback does not open an AF_ROUTE raw socket for change notifications.
It keeps the initial interface snapshot and upstream monitoring logic.
The 15-second timer checks for large jumps in elapsed time. It does **not**
guarantee an interface refresh every 15 seconds. Restart the helper after
changing networks if the old route remains in use. Actual calls still use
ordinary UDP and the existing pairing and relay rules. The build does not
change any system policy, network settings or permissions.

The fixture tests need neither Cargo nor a populated registry.

```sh
python3 -B iroh/tests/test_mac_build.py -v
```
