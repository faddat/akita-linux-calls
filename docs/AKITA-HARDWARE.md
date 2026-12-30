# Pixel 8a on real hardware

On 27 December 2026, one unlocked Pixel 8a MP1.0 booted our Linux kernel
twice and ran Manjaro ARM from RAM on both boots. The second boot reached
the Phosh desktop. The phone and a Mac exchanged two different synthesized
voices directly over Iroh on both boots.

**Keep another working phone. This lab cannot provide cellular or emergency
calls.** A USB host must supply the root on each boot. Changes in the
running filesystem disappear on restart. There is no public installer.

## How the phone booted

The device had stock build `CP4A.261205.008.B2`. A matching full OTA
restored a second bootable stock slot. Before the trial, Android booted
on A, completed update cleanup and reported the same build as the prior
boot on B. The bootloader reported both slots successful and bootable,
with no snapshot operation pending.

The private hardware experiment replaced **five boot images on B** and
selected B. The images use a separate owner key for the boot and init_boot
footers. No change was made to the top-level vbmeta, radio firmware,
bootloader or Android userdata by the Linux deployment. The handset was
already unlocked. The [offline package](../boot/) alone lacks these footers.
No claim is made for a locked phone, another bootloader or another device.

| Component | Observation |
| --- | --- |
| Linux | `7.3.0-rc6-akita-lab2-03014b76-display330-tmu`, ARM64, `google,zuma-akita` |
| Early boot | A CDC NCM USB gadget appeared on the same port. macOS bound AppleUSBNCMData and assigned an IPv4 link-local address. |
| Root | The pinned SSH receiver verified all 710,127,616 bytes of SquashFS in memory. The bootloader-return timer recorded arming at 600 seconds and disarming on the verified root. |
| Running OS | A separate pinned SSH service confirmed Manjaro ARM, systemd as PID 1, a read-only SquashFS lower layer and a volatile overlay. No internal disk or default route was visible. |
| Display | A DRM connector query changed DSI-1 from unknown to connected at 1080 × 2400. The 60 Hz gs-decon driver reported an enabled output once Phosh started. Frame-start and frame-done counters advanced. |
| Input and desktop | Goodix Berlin registered. Phoc and Phosh ran under an unprivileged user. The local operator provisioned a temporary PIN through a private prompt. Rendering used Pixman. Panthor could not load the Mali firmware. |
| Power | Four SoC zones and a battery gauge returned readings. Charging control, sensor accuracy, long-term cooling, suspend and battery runtime remain unverified. |

The first session ended in a restart after the two calls. The next boot
reported `reboot` and `charger`. A battery image stayed on the display
while Linux was already reachable over USB. The cause of the restart
was not established. The 600-second loader timer had already disarmed.
Re-sending the root was sufficient. No further partition write was needed
to run Manjaro again.

The hardware experiment used private, device-specific checks and a
temporary locked seat while waiting for the operator to choose a PIN.
The public [host verification](../native/USB.md) and
[synthetic peer test](../iroh/probe/) also ran against that second boot.
The public [seat command](../native/SEAT.md) asks for a PIN before launch.
The operator unlocked the physical desktop and the SIP dialer started
listening. The desktop and PIN existed only for that RAM session.

## Two-way Iroh measurements

Each endpoint generated its own temporary identity, pinned the peer,
and performed its own Opus encode and decode. The host supplied two
synthetic WAV fixtures over the authenticated control pipes before dialing.
Media then crossed the USB network directly in QUIC datagrams on UDP 7777.
Neither side used a relay, a SIP server, a microphone or an audio output.
The second boot used [the macOS build](../iroh/build/MAC.md)
and the [USB probe](../iroh/probe/usb.py).

| Caller | Receiver | Frames received | Peak gap | Correlation | STOI |
| --- | --- | ---: | ---: | ---: | ---: |
| 8a | 8a | 500/500 | 22.65 ms | 0.95713 | 0.99037 |
| 8a | Mac | 500/500 | 21.23 ms | 0.95166 | 0.98668 |
| Mac | 8a | 500/500 | 22.09 ms | 0.95713 | 0.99037 |
| Mac | Mac | 500/500 | 21.61 ms | 0.95166 | 0.98668 |

Each row scores what that receiver decoded from the opposite endpoint.
Both peers sent audio for ten seconds in each call. The peak gap is the
longest interval between local media reads. It includes process scheduling.
It cannot establish mouth-to-ear latency. Both calls closed cleanly. An
earlier prototype on the first boot also delivered 2,000 of 2,000 frames.

The [Iroh Check](../iroh/touch/) backend then completed two more
approximately 11-second exchanges. The phone received 550 and 551 frames.
The Mac received 548 and 549. Network round trips were about 2.4–5.5 ms.
These used the physical phone and generated speech. The screen controls
and taps were tested separately on virtual phones.

## Wi-Fi and audio

With network management services inactive and new wireless devices blocked,
the PCIe PHY and host drivers bound. The bus trained at Gen2 ×1 on its first
attempt. A single `14e4:4449` endpoint appeared. The `brcmfmac` and WCC
modules loaded owner-sourced BCM4383/2 firmware `20.25.929.120`, and Linux
created a wireless interface. USB stayed up throughout. The interface
remained administratively down and software blocked. No access point
or Wi-Fi data path was tested in this step.

The first driver load exposed a missing `regulatory.db`. The upstream
database and detached signature from Debian's `wireless-regdb`
`2026.09.03-1~deb13u1` matched the signing certificate compiled into
this kernel. A reload in the volatile overlay succeeded with country
`00` retained and WLAN still blocked.

The [audio inventory](../audio/) found no built-in capture or playback
endpoint and no duplex USB headset. There was no cellular data interface.
Iroh over USB establishes network and codec operation. Wireless operation,
real voice input and output, carrier registration and emergency service
remain open.

## Recovery limits

Android A was verified immediately before the first experiment. On 30
December 2026 the same handset reported a completed Android 17 boot on
A, the same stock build and an unlocked bootloader. The transition was
not observed. This leaves the reason for the switch, integrity of personal
data and remaining B retries unknown. See the [slot lifecycle](AKITA-SLOT-LIFECYCLE.md).
This RAM kernel omits UFS
and does not mark a slot successful. The [Android slot rules](https://source.android.com/docs/core/architecture/bootloader/updating)
allow only a limited number of attempts before fallback. Do not assume a
specific number of boots remain. Never erase shared storage on the assumption
that two boot slots provide two independent copies of user data.

Keep private keys, firmware, phone identifiers, archives, images, raw logs,
network details and voice samples outside the public checkout.
