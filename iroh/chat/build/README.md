# Build the chat core on Apple Silicon

Run from the repository root. Pick a private output directory outside the source tree. Each selected target builds serially with three Cargo jobs. The wrapper uses a temporary Cargo home and target directory, and refuses to replace prior outputs. The files implement [mm_chat.h](../mm_chat.h) and the [chat API](../API.md).

| Target | Rust target | Release files |
| --- | --- | --- |
| mac | aarch64-apple-darwin | mac/libmm_chat.a and mac/mm-chat |
| ios | aarch64-apple-ios | ios/libmm_chat.a |
| sim | aarch64-apple-ios-sim | sim/libmm_chat.a |
| android | aarch64-linux-android | android/libmm_chat.a |
| linux | aarch64-unknown-linux-musl | linux/mm-chat |

## Prerequisites

- Python 3.12 or newer, Rust 1.98.1 for aarch64-apple-darwin, Cargo, Xcode command line tools, and the installed Rust standard libraries for each selected Apple or Android target. The wrapper disables rustup automatic installation.
- For Apple static libraries, put LLVM’s `llvm-strip` on PATH. The Android build uses the NDK copy. Rebuild all Apple archives together when updating the C header. The QR reader uses the locked Apple-only `rqrr` dependency without default features. ImageIO handles image files.
- For iOS, select Xcode with the iPhoneOS and iPhoneSimulator SDKs. Deployment targets are macOS 11 and iOS 16. Use the corresponding archive for device or simulator even though both are arm64.
- For Android, point `ANDROID_NDK_HOME` or `--ndk` at NDK 28.2.13676358. The build uses the NDK's arm64 API 26 compiler and LLVM archiver.
- For Linux, pass the existing [Linux ARM64 build cache](../../build/README.md) via `--linux-cache`. The wrapper checks both original archive hashes and unpacks Rust std and Zig 0.15.2 in private scratch. It uses the existing Zig CC and AR wrappers, Rust's bundled linker, and a static musl C runtime.
- Allow about 5 GiB of temporary storage for a clean multi-target build. Use a trusted local checkout, local Cargo cache, and a private output path.

## Commands

For one or more targets, select them explicitly.

```sh
python3 -I -B iroh/chat/build/build.py "$HOME/mm-chat-apple" --target mac ios sim
python3 -I -B iroh/chat/build/build.py "$HOME/mm-chat-android" --target android --ndk "$ANDROID_NDK_HOME"
python3 -I -B iroh/chat/build/build.py "$HOME/mm-chat-linux" --target linux --linux-cache "$IROH_CROSS_CACHE"
```

Omit `--target` to build all five. All compilation uses `cargo build --offline --locked --release`. The wrapper copies public crates.io sparse index data and matching, checksum-verified archives from the local Cargo home and, for Linux builds, the Linux cache. It avoids copying credentials and Cargo configuration. For a missing target-specific crate, add `--fetch-missing` to allow a separate `cargo tree --locked` step to retrieve dependencies into the temporary cache. The temporary cache is discarded when the command exits. No global packages, SDKs, or Rust targets are installed.

```sh
python3 -I -B iroh/chat/build/build.py "$HOME/mm-chat-all" \
  --ndk "$ANDROID_NDK_HOME" --linux-cache "$IROH_CROSS_CACHE"
python3 -I -B iroh/tests/test_chat_build.py
```

The original manifests and registry sources stay untouched. Only the macOS project copy uses [the existing polling monitor recipe](../../build/MAC.md). It validates the locked netwatch 0.20.3 archive before substituting that crate's own polling backend. iOS, simulator, Android, and Linux use the unmodified registry dependency. The recipe remaps the Rust sysroot, the home directory, private source and Cargo paths, and the selected NDK path in Rust and native compiler output. It removes producer debug records with `llvm-strip --strip-debug` before linking the C check. A final byte scan rejects remaining macOS home or private build path markers in any output. This scan covers the core artifacts only. Check the final app separately after linking client code. Separate release invocations may produce different hashes because of SDK, compiler, and build-directory differences.

## Optional voice builds

Pass `--voice` to include foreground calls and the version probe. Keep this
output separate. The clients also require their own `--voice` option.

```sh
python3 -IB iroh/chat/build/build.py "$HOME/mm-voice" --voice \
  --ndk "$ANDROID_NDK_HOME" --linux-cache "$IROH_CROSS_CACHE"
"$HOME/mm-voice/mac/mm-chat" --voice-version
python3 -IB iroh/chat/tests/voice.py "$HOME/mm-voice/mac/mm-chat" \
  --legacy "$HOME/mm-chat-apple/mac/mm-chat" --timeout --blocked-reader
```

The version probe prints `1` without starting an endpoint. The [voice
check](../VOICE.md#test-without-live-audio) uses temporary identities on
loopback. The voice link check also resolves `mm_voice_version`. Build
all parts from the same revision. The ABI version does not distinguish
early LAN-only builds from clients with the separate relay opt-in. The
[relay check](../VOICE.md#test-across-networks) needs Internet access
and explicit consent on each device.

## Integration checks

The wrapper links [link.c](link.c) against each static archive and checks the command-line binary formats. The link tests resolve all five C functions without starting an endpoint. The Apple link uses CoreFoundation, Foundation, Security, SystemConfiguration, iconv, objc, and resolv. Add Network for iOS and its simulator. Android performs a shared-library link with no undefined references and 16 KiB page alignment. Link the JNI adapter against the static archive and Android's log, android, dl, and m libraries. A final app still needs the platform client, packaging, runtime permissions and an end-to-end test. The Linux and macOS commands use `mm-chat --stdio` with the JSON protocol in the API document.
