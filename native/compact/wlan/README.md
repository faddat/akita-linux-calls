# On-device Wi-Fi for the compact Pixel 8a build

**Hardware trial pending.** This optional build adds a small Wi-Fi panel
beside Mobile Chat. It starts with the radio off and needs no SSH access.
The unit files, imports, offline package, initial screen, and simulated
power controls have been checked. A [two-radio QEMU test](sim/) on the
same Manjaro root also passed WPA2 association, DHCP, local DNS,
two-way Iroh chat and removal of the temporary network profile. A real
access point, Internet access and chat over the Pixel radio remain unverified. Use a
trusted lab network. Keep a separate working phone for communication.

## Build and verify

Use the [compact ARM64 builder](../). Prepare the four matching Akita
[Wi-Fi firmware files](../../../wifi/) and the [verified regulatory
database](../../../wifi/REGDB.md) in separate private directories.
Each must include its own `MANIFEST.sha256`. These files stay local.
No Bluetooth firmware or credentials belong in this build. The base
apps stage can omit owner firmware. The selector adds only these six
assets when `--wifi-lan` is present.

With `--wifi-lan`, assembly checks that the target kernel exposes
`/proc/config.gz`, includes NCM even without the USB service, verifies
signed regulatory data and disables UFS and modem drivers. Before
creating output it runs the [static preflight](../../../wifi/akita_lab_preflight.py)
with `--wifi-dtb-only` to check the compiled device tree for the Akita
PCIe host, Wi-Fi endpoint, restricted DMA pool and PHY. This check skips
Bluetooth and never accesses a radio.

Use the same `repo`, `src`, `kernel`, `AKITA_CHAT_BINARY` and
`AKITA_CHAT_SHA256` as the compact builder. The source package database
must match NetworkManager 1.46.0-2 and wpa_supplicant 2:2.10-8. Run as an
unprivileged user inside the disposable ARM64 builder.

```sh
out="$PWD/compact-wifi"
wifi=/absolute/path/to/owner-wifi
regdb=/absolute/path/to/staged-regdb
"$repo/native/compact/assemble.sh" akita "$src" "$kernel" "$out" \
  --wifi-lan "$wifi" "$regdb"
python3 -IB "$repo/native/compact/verify.py" "$out/boot" --ramdisk-only \
  --mode akita --wifi-lan "$wifi" "$regdb" --enroll-build "$out/build" \
  --chat-sha256 "$AKITA_CHAT_SHA256"
```

For a second network over the cable, put `--usb-network` before
`--wifi-lan` in both commands. Use the [offline Pixel package
instructions](../#check-a-pixel-8a-candidate-offline) for the five
unsigned Android v4 containers. Supply the same network options when
checking the resulting package. For example, for Wi-Fi only run

```sh
python3 -IB "$repo/native/compact/verify.py" "$out/boot" "$out/unsigned" \
  --unpack-bootimg "$tools/tools/mkbootimg/unpack_bootimg.py" \
  --mode akita --wifi-lan "$wifi" "$regdb" --enroll-build "$out/build" \
  --chat-sha256 "$AKITA_CHAT_SHA256"
```

The offline builds produced a 65,241,331-byte initramfs with Wi-Fi alone
and a 65,242,888-byte one with Wi-Fi and USB networking. Both fit the
66,900,000-byte limit. Sizes may change on rebuild. The checks include
the copied firmware bytes, regulatory pins, service links, masks, module
release, executable formats and the local control scripts. They do not
authenticate every byte of third-party packages. Use verified packages
and keep all output private. Neither command flashes or signs a phone.

## Intended handset flow

For a router-free trial, the optional
[Android hotspot host](../../../iroh/chat/android/hotspot/) can offer
nearby Wi-Fi. Use a compatible WPA2 network and stay on the local
profile. The host can scan the Manjaro chat QR in its scanner build.
The real 8a radio and Android-hosted link still require testing.

1. Enroll a temporary PIN and unlock Phosh. Open **Wi-Fi**. Only a local
   control socket starts by default. **Turn on Wi-Fi** permits wireless
   transmission and discovery for this session.
2. Choose a trusted WPA2 Personal network using AES-CCMP. Tap **Scan**
   to refresh. Select the intended access point and enter the passphrase
   on the handset. Hidden networks, enterprise logins, WPA3-only and open
   networks are outside this profile.
3. Wait for a Wi-Fi IPv4 address. For direct pairing use an isolated
   network that permits peer UDP traffic. **Mobile Chat → Local network**
   supports `10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16` and link-local
   addresses from `169.254.1.0` through `169.254.254.255`. Tap **Refresh**
   or **Refresh addresses**, select the matching Wi-Fi address if listed,
   and follow the [pairing instructions](../../../iroh/chat/).
   Other leases, including `100.64.0.0/10`, keep Wi-Fi connected but
   cannot be used for direct pairing. To pair directly, move both devices
   to a network that assigns supported addresses. **Internet relay** requires
   explicit selection on both peers and a working Internet connection.
4. Stop sharing and use **Turn off Wi-Fi** to tear down the session.
   Closing the panel leaves the radio active. The manager has a 30-minute
   limit. If the panel shows **Wi-Fi status unknown**, use **Check again**
   to read the status or **Retry stop** to request another shutdown.
   Assume Wi-Fi may still be active until the panel confirms **Wi-Fi is off**.

## Scope

The GTK client runs as `handset`. It sends only status, enable and stop
commands to the root service. The selected access point and password go
directly to NetworkManager over the local system bus. The connection uses
a [volatile profile](https://networkmanager.dev/docs/api/1.46/gdbus-org.freedesktop.NetworkManager.html),
restricted to the handset user, with autoconnect off. DHCP can set a
default route and DNS. Automatic connectivity checks are disabled.
The local Wi-Fi policy limits the handset to scanning, controlling its
network and editing its own connections.

The controller checks the embedded root, active Phosh seat, board,
kernel, disabled storage and modem, firmware, PCIe station and matching
rfkill switch. A lock hint can block activation. Lack of that hint cannot
prove that a person unlocked the screen. The manager runs only after an
explicit request. Its unit is bound to Phosh and the supplicant. Failure
and shutdown hooks attempt to block just the checked station and remove
volatile networking state. The larger [USB-admin Wi-Fi helper](../../../wifi/mobile/)
has a different access model and keeps its original safeguards.
