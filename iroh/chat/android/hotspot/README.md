# Nearby hotspot on Android

Use one Android 13+ phone to host a local Wi-Fi network. A second
Android, iPhone, Mac or Manjaro device can join it and use the same
[local Iroh chat](../../). Only the host needs this optional Android
build. No Internet relay or router is needed. There is no SIM calling,
Internet tethering, disconnected message delivery or emergency service.

**Lab status.** Android's UI was tested with a simulated network and
camera. The packaged chat code ran on Android Runtime opposite Manjaro
on simulated WPA2. A real Android hotspot, camera capture and a join
from the physical Pixel still need testing.

<p>
  <img width="31%" src="../../../../docs/screens/android-hotspot-intro.png" alt="The separate Create hotspot step in the Android activity">
  <img width="31%" src="../../../../docs/screens/android-hotspot-ready.png" alt="Join Wi-Fi first, then confirm the new interface and start sharing">
</p>

These renders use the Android activity under Robolectric and a synthetic
address. Your phone can show a different interface and address.

## Make a connection

1. On the host, open **Local network → Nearby hotspot → Create hotspot**.
   Allow Nearby devices if prompted. Android can disconnect your current
   Wi-Fi. Leave the app visible.
2. Once Android makes a new address available, tap **Show Wi-Fi details**.
   Show the name and password only to your friend. If there is a Wi-Fi QR
   code, your friend can scan it with the system camera or Wi-Fi settings.
   Manual entry also works. This network has no Internet. Stay connected.
3. Check the host address. If the joining device lists a router or gateway,
   compare it with the address shown on the host. Stop on any mismatch.
   On the host tap **Start sharing**. This is a separate consent step.
4. On the other device open Mobile Chat and select **Local network** (or
   **Local** on Apple). Choose that device's Wi-Fi address. Refresh if
   needed. Use one of the pairing options below.
5. Check the two full IDs against the other screen before accepting.
   Send a short message each way and look for **Delivered**. To try
   [foreground calls](../../VOICE.md) both ends need a voice build and
   a suitable audio device. Use a headset.
6. **Disconnect** returns to the sharing screen. **Stop** closes chat and
   releases this app’s Wi-Fi request. Leaving the app so it is no longer
   visible also stops sharing. The host session lasts up to 30 minutes.
   If setup was cancelled, the app closes any late reservation when
   Android delivers it. Other apps can hold the network open.

### Pair with one chat invite

The Wi-Fi QR in step 2 joins the network. A separate chat invite connects
two endpoints and still requires manual confirmation.

- **Manjaro or Mac joining a host with the scanner.** On Manjaro or Mac
  start sharing and choose **Show QR** or **Show my QR code**. On the
  Android host tap **Scan friend’s QR** under **Have an invite?**. Allow
  camera access if desired. Keep the full code in view. Check the field
  and tap **Connect** on Android. This scanner stays in the host app.
- **iPhone or Android joining the host.** Tap **Show QR** on the host.
  On iPhone start sharing before scanning. On the Android scanner build,
  scan before sharing. Tap **Connect** on the joining device. See the
  [platform-specific QR steps](../../#use-a-qr-image).
- **Text only.** One person starts sharing and copies a fresh invite
  privately. The other starts sharing, pastes the invite and taps
  **Connect**. Do not post a code or invite publicly. Clipboards can
  retain previous values.

## Build offline

Follow the [Android prerequisites](../#build-offline). Use a private
output folder outside the repository and paths to the pinned
[ZXing Core JAR](../#optional-qr-support-for-private-testing) and Rust
archives. From `iroh/chat/android` run

```sh
python3 -IB build-offline.py --hotspot --output "$HOME/mm-hotspot-text" \
  --library "$TEXT_LIBS/android/libmm_chat.a" --zxing-core "$ZXING"

python3 -IB build-offline.py --hotspot --voice --qr-camera \
  --output "$HOME/mm-hotspot-voice" --library "$VOICE_LIBS/android/libmm_chat.a" \
  --zxing-core "$ZXING"
```

These are private, disposable, debuggable builds. The first uses
`org.manjaro.mobile.chat.hotspot`. The second uses
`org.manjaro.mobile.chat.hotspot.voice` and requires the
[voice archive](../../build/#optional-voice-builds). They have separate
identities from ordinary Chat and from each other. Installing an APK is
a separate step. Rebuilding produces a new debug signing key.

Only `--hotspot` selects API 33 minimum, `CHANGE_WIFI_STATE` and
`NEARBY_WIFI_DEVICES` with `neverForLocation`. The target SDK remains 36.
Only `--voice` adds microphone permission. Only `--qr-camera` adds camera
permission and the scanner. Omit the JAR and scanner flags for manual
entry. No camera is required to show a code.

## How it behaves

- The host asks Android to create a [local-only hotspot](https://developer.android.com/develop/connectivity/wifi/localonlyhotspot).
  Android chooses the network settings. The app uses the
  [reservation](https://developer.android.com/reference/android/net/wifi/WifiManager.LocalOnlyHotspotReservation)
  and accepts supported password-protected WPA2, transition or WPA3
  networks. No password is saved to chat history, a file or the clipboard.
  Details hide on pause, on dismissal or after 45 seconds. The join QR
  is only displayed for supported WPA2-compatible configurations and
  unambiguous names and passwords.
- The app compares local Wi-Fi interfaces before and after the request.
  It needs one new private IPv4 address on a distinct, recognized
  adapter. There is no assumed IP range beyond RFC 1918 and no discovery
  scan. A name and an address are hints. They cannot prove ownership
  of an interface or detect an identical replacement between samples.
- If the host shows no new address after 20 seconds, disconnect from
  existing Wi-Fi and try again with Wi-Fi enabled. Android may hide,
  share or reuse a network interface. The app refuses to guess. If
  necessary, use a separate private access point.
- The host checks the same adapter and address again before sharing
  and about every two seconds during use. Losing the address or the
  Nearby devices permission ends the session. A blocked adapter query
  also stops it. No automatic restart, public relay or cellular fallback.
- Manjaro's compact Pixel Wi-Fi panel supports a WPA2 Personal network
  using AES-CCMP. A WPA3-only host can require a different network.
  Client isolation or local firewalls can prevent pairing.

## Repeat the checks

The builder runs JVM tests of address selection and credential handling.
With the JAR it also checks the Wi-Fi QR round trip. Use `--host-tests`
in place of `--library …` to run those checks on their own.

Add `--hotspot` to the [Mac and Android activity test](../../tests/activity/).
Match the APK's `--voice` and `--qr-camera` options. It checks the nearby
permission flow, host-address handoff, protected Wi-Fi details, reading
the join QR, stopping on network changes, timeouts and cancellation.
The scanner variant uses generated frames and a simulated camera. A
separate run pairs the Android activity with a SwiftUI window on loopback.

Use the [Android Runtime Wi-Fi simulation](../../../../native/compact/wlan/sim/#android-apk-and-manjaro)
for packaged Java and JNI testing. That test starts a software access
point in Linux. It does not start Android's hotspot service or test a
physical radio.
