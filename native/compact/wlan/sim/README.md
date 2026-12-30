# Test Mobile Chat over simulated WPA2

This is a diskless QEMU test. Two Linux `mac80211_hwsim` radios connect
a private access point and a station inside one guest. The station uses
the **same read-only Manjaro filesystem** as the compact Pixel Wi-Fi
candidate. The kernel for this test is Debian ARM64. There is no host
network adapter, attached USB device, disk, physical radio or Internet route.

Three consecutive boots passed with the Wi-Fi and USB build. Each run
tested the following path.

1. Create a fresh WPA2 Personal network inside the guest. Use a different
   passphrase each boot and a separate network namespace for the access point.
2. Start the packaged wpa_supplicant and NetworkManager with the compact
   configuration. Log in the `handset` test process through a local systemd
   PAM session. Check that it is active, unprivileged and local.
3. Invoke the [Wi-Fi panel's client](../client.py) over the system bus.
   Scan, select the test network and activate it with a volatile profile.
   Confirm a DHCP lease in `10.77.8.20–30`, no default route and a local
   DNS answer for `chat.test`.
4. Start two instances of the installed [Iroh chat core](../../../../iroh/chat/)
   under UID 1000. Bind one to the station lease and the other to the
   access point at `10.77.8.1`. A one-use local socket carries the test
   commands and events. The two chat endpoints use the simulated wireless
   link for their Iroh connection. Check both full IDs, decline a request,
   dial from each side and verify four UTF-8 deliveries including Khmer
   and 4,096-byte text.
5. Stop both endpoints, disconnect and check that NetworkManager removed
   the temporary connection and address. Stop the services and discard
   the VM. The host requires 24 ordered status markers. It writes no
   serial log and prints only a fixed result.

The test supplies its own early init, service startup and input fixtures.
It never runs the Pixel driver startup or shutdown hooks. This leaves the
physical radio, RF controls, regulatory behavior, UI gestures, Wi-Fi
coverage, Internet, cellular data and power management unverified.
The default run checks text chat. You can also opt into the
[silent voice test](#silent-voice-test).

## Prepare an offline bundle

Use a disposable Debian 13 ARM64 builder with a trusted local checkout,
Python 3.11+, `busybox-static`, `kmod`, an installed raw arm64 Image and
the matching modules for the running kernel. Build and audit the
[compact Wi-Fi image](../) first. Keep its `root.sqfs` file. Record its
SHA-256 when you build it. On a Mac you can run `shasum -a 256 root.sqfs`
on the known-good copy. Always use trusted inputs. A checksum stored next
to a file cannot authenticate its source.

The test utilities are `iw`, `hostapd` and `dnsmasq`. The builder only
reads their executables and ELF dependencies. You can use installed tools
on the disposable builder or extract verified Debian packages in a fresh
directory. We used the latter to avoid starting network services there.

The tested Debian kernel was `6.12.122+deb13-arm64` with loadable hwsim,
loop, overlay, SquashFS, virtual RNG and the standard CCMP support modules.
We used `iw` 6.9, `hostapd` 2.10 and `dnsmasq-base` 2.91. If you need to
obtain these packages, do so on your trusted Debian builder ahead of the
offline build. With an up-to-date signed APT index, this optional download
and extraction step needs no sudo.

```sh
umask 077
private=$(mktemp -d)
mkdir "$private/debs" "$private/tools"
(
  set -eu
  cd "$private/debs"
  apt-get download hostapd dnsmasq-base iw libnl-3-200 libnl-genl-3-200 \
    libnl-route-3-200 libnftables1
  for pkg in ./*.deb; do
    dpkg-deb -x "$pkg" "$private/tools"
  done
)
```

Run as a regular user from the repository root. Use canonical absolute
paths. Set `SQFS` to the verified compact `root.sqfs` and `ROOT_SHA256`
to its recorded digest. Choose a fresh output folder under a mode-0700
parent outside the checkout. If using installed tools, set `private` to
a new private directory and omit the `--tools` argument.

```sh
python3 -IB native/compact/wlan/sim/build.py "$SQFS" "$private/bundle" \
  --root-sha256 "$ROOT_SHA256" --tools "$private/tools"
```

The builder never loads a module or configures a network. Keep the three
output files private. They include your original compact filesystem and
can contain owner firmware. Do not flash the test archive or put it in
a Pixel boot package.

## Run on the QEMU host

Transfer the bundle privately, preserving mode 0700 on the directory and
0600 on each file. Set `BUNDLE` to the absolute directory path. The host
needs Python 3.11+, `qemu-system-aarch64` and about 1.6 GiB of guest RAM.
Use the repository root as the working directory.

```sh
python3 -IB native/compact/wlan/sim/run.py "$BUNDLE"
```

The runner checks the private directory, filenames, file types, sizes
and SHA-256 checksums. It takes private copies, boots without a display
and terminates QEMU after the run. The verified Mac used Apple Silicon
and HVF. Linux hosts can use KVM with a compatible ARM64 CPU. Software
emulation can exceed the deadline.

Run the synthetic checks without a VM or a network using

```sh
python3 -IB -m unittest discover -s native/tests -p 'test_wlan_sim*.py'
```

## Android APK and Manjaro

This optional test replaces the access point's Linux client with the
Android app’s Java bridge and native library under Android Runtime (ART).
The station still runs the chat executable from the compact Manjaro
filesystem. The Android files stay in a **separate disposable archive**.
They are never part of the Pixel Linux image.

We tested both the QR image and the live scanner APK builds. Each passed
three fresh QEMU boots. A run checks 26 markers, including the mounted ART
filesystem and a JNI input check. The clients decline the first request,
connect once in each direction and acknowledge four messages. The chat
traffic crosses the simulated WPA2 link. The control socket carries test
commands and results only. This exercises the APK, ART and Bionic with
the Linux guest kernel. The [activity and scanner test](../../../../iroh/chat/tests/activity/)
covers UI behavior separately. Neither test uses a physical phone or camera.

### Build the separate test archive

Use the same unprivileged Debian ARM64 builder with `mksquashfs` and the
current base bundle. Prepare a private Android 35 runtime as described in
the [ART test](../../../../iroh/chat/tests/art/). The tested input was a
minimal, trusted test directory containing the Android runtime and linker
files, with no device data. The [packager](build_art.py) selects specific
directories, executable names and library formats. It requires the
`system`, `apex` and `linkerconfig` trees, relative `bin` and `etc` links,
and only these three inputs from `data/local/tmp/mm`.

| File | Check |
| --- | --- |
| `app.apk` | Verified local debug build with its independently recorded SHA-256 |
| `art-peer.jar` | Pinned fixture containing only the JavaPeer test class |
| `lib/libmobile_chat.so` | Byte match with the APK’s ARM64 library |

Set mode 0700 on the input root and the private output parent, and 0400
on those three files. No elevated privileges are needed. Record the file
digests on the original build host before transferring them to the lab.
`JAR_SHA256` is the digest of the **whole JAR file**, distinct from the
DEX digest printed by the fixture build. Use absolute paths and a new
output directory outside the checkout.

```sh
python3 -IB native/compact/wlan/sim/build_art.py "$ART_ROOT" "$ADDON" \
  --apk-sha256 "$APK_SHA256" --jar-sha256 "$JAR_SHA256"
```

Keep all owner-supplied files private. The project distributes no
Android runtime, system image, test APK, device firmware or signing key.
Transfer the add-on folder privately with the same permissions as the
base bundle. Verify each folder against its own build records.

### Run with the APK

```sh
python3 -IB native/compact/wlan/sim/run.py "$BUNDLE" --android-runtime "$ADDON"
```

This option allocates 4 GiB of guest RAM. On the tested build, ART could
not reserve its startup memory in a 2 GiB guest. The runner verifies the
two archives and joins them in a temporary copy on the QEMU host.
The guest checks the Android filesystem hash, mounts it read-only and
launches the test class as UID 1000 in the isolated access point namespace.
The class calls the APK’s own bridge. Stale base images built without the
ART option in their init script refuse the extra boot flag. Rebuild the
base bundle with the current sources if the checks stop there.

## Silent voice test

Use `--voice` to check call signaling and two-way voice data over the
same simulated WPA2 link. Build a fresh base bundle using the current
guest scripts and a compact `akita` root built with `--wifi-lan` and
a voice-capable `/usr/local/bin/mm-chat`. The `virt --silent-calls`
preview uses a different network and omits the required Wi-Fi client.
This simulation boots its own kernel and does not need signed partitions
or an attached phone. For the ART variant, also rebuild the separate
add-on with a voice-capable APK and its matching ARM64 library. The
runner uses the clients in those archives and never installs software.

Run the first command for two Manjaro clients or the second for Manjaro
and the APK bridge.

```sh
python3 -IB native/compact/wlan/sim/run.py "$BUNDLE" --voice
python3 -IB native/compact/wlan/sim/run.py "$BUNDLE" --voice --android-runtime "$ADDON"
```

Only `--voice` adds `wlab.voice=1`. In each chat direction the receiver
declines the first call and explicitly answers the next. Both peers send
synthetic 640-byte PCM frames at 20 ms intervals. The test checks that
muting the caller suppresses its frames while the other peer continues
sending, then checks both directions again after unmuting. Each active
direction must deliver at least 12 of 24 frames per phase with matching
bytes. The peers hang up before exchanging text.

The host requires 26 ordered markers for two Manjaro clients or 28 with
the APK bridge. Each voice result must immediately precede its matching
chat result. QEMU has no audio device, and the test uses no microphone,
recordings or playback. Physical audio routing, call quality and Android
UI behavior remain untested here.
