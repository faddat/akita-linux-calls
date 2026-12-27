# Optional UAC2 USB audio gadget

This is an optional bridge for native Wi-Fi calls when the Pixel 8a is attached
to a computer. Akita remains the USB peripheral. The Mac is the USB host and
selects the phone as a class-compliant USB Audio Class 2 input/output device.
The UAC2 ALSA card is virtual: the phone-side call app uses it for both audio
directions, while the Mac routes it to the Mac's chosen speakers and
microphone. This avoids requiring Akita's built-in speaker path during an
initial VoIP milestone.

No Mac was attached or accessed during this work. A Mac deployment still needs
the phone's gadget to be enabled deliberately and the Mac app to choose the
UAC2 input/output endpoints. The Mac's microphone and speakers are never
selected or opened by the phone-side setup itself. Check macOS microphone
privacy for any app that will use the USB input.

## Akita kernel config

The shared kernel config fragments currently have gadget support and NCM:

| Kconfig | Current fragments | UAC2 use |
| --- | --- | --- |
| `CONFIG_USB_GADGET` | `y` | Linux peripheral framework |
| `CONFIG_USB_CONFIGFS` | `y` in `omamobile.config` | Configurable composite gadget |
| `CONFIG_USB_LIBCOMPOSITE` | `y` | Composite function framework |
| `CONFIG_USB_CONFIGFS_NCM` | `y` | Existing USB network function |
| `CONFIG_USB_DWC3_DUAL_ROLE` | `y` | DWC3 role support; actual role still depends on the board/PHY and runtime policy |
| `CONFIG_SND` | `m` in arm64 defconfig | Needed for UAC2's virtual ALSA PCM |
| `CONFIG_USB_CONFIGFS_F_UAC2` | not set | **Enable `y`** to select `USB_F_UAC2`, `USB_U_AUDIO`, and `SND_PCM` |

No separate production `CONFIG_USB_DUMMY_HCD` is required. That config is for
the virtual test controller only. UAC2 Kconfig and configfs attributes are
documented in the [Linux gadget testing guide](https://docs.kernel.org/usb/gadget-testing.html)
and [USB gadget Kconfig](https://github.com/torvalds/linux/blob/master/drivers/usb/gadget/Kconfig).

## Share one composite gadget with NCM

Compose UAC2 and NCM under the existing gadget and the same configuration. The
configfs shape is:

```text
/sys/kernel/config/usb_gadget/<existing-akita-gadget>/
  functions/ncm.usb0
  functions/uac2.usb0
  configs/c.1/ncm.usb0 -> functions/ncm.usb0
  configs/c.1/uac2.usb0 -> functions/uac2.usb0
```

Keep the existing gadget's descriptors, MAC addresses, NCM function and UDC
ownership. Do not create a second gadget or bind a second function to the UDC.
Have the device's existing gadget setup create both links before it binds the
UDC at boot; adding a function after binding can require a disconnect/rebind
and can drop the USB networking lifeline.

The UAC2 function should advertise a conservative two-channel, 48 kHz profile
in both directions (`p_chmask=3`, `c_chmask=3`, `p_srate=48000`,
`c_srate=48000`, `p_ssize=2`, `c_ssize=2`). These values describe the virtual
USB stream; they do not change the AoC mic or CS35L41 speaker path. Actual
latency and Mac compatibility remain unverified.

## Safe routing

On the phone, inspect the ALSA/PipeWire card after the host enumerates the
gadget. Select its **capture PCM as the call microphone source** (Mac audio
sent to the phone) and its **playback PCM as the call speaker sink** (phone
audio sent to the Mac). On the Mac, select the Akita UAC2 input for the app's
microphone and the Akita UAC2 output for the app's speaker. These endpoint
names are intentionally directional; verify them in each OS's device list.

No stream starts merely from creating the UAC2 function. Keep automatic
microphone capture disabled until the user starts or joins a call. Do not route
the host capture stream to a physical speaker or host microphone in a test.
During first bring-up, use only generated test tones and a null sink/source.

## Virtual test result and boundary

The Debian 13 ARM64 builder VM has `CONFIG_USB_CONFIGFS_F_UAC2=y` and UAC2/NCM
modules. I repeated the bind attempt using a configfs UAC2+NCM gadget inside
new private network and mount namespaces. The test script accepted only a
loopback interface and no default routes, enabled no PCM stream, and removed
its gadget and modules at exit. Binding failed at UAC2 function setup. The
kernel log reported `afunc_bind:1251 Error!` and UDC start `-19` (`ENODEV`).
Linux `dummy_hcd` source explicitly says its emulation does not include
isochronous endpoints, which UAC2 requires. The repeatable bind check is
[`test-dummy-hcd-uac2.sh`](test-dummy-hcd-uac2.sh); run it only in an isolated
VM namespace:

```sh
sudo unshare -n -m -- ./test-dummy-hcd-uac2.sh
```

Separately, a Wi-Fi lab run in a different disposable VM clone passed an
NCM-only dummy_hcd test: static link-local addresses, ping, and a 2 MiB TCP
SHA-256 transfer in private network namespaces. It did not include UAC2 and
does not establish a combined gadget audio data path.

The same composite gadget was also exported and attached over USB/IP using a
private network namespace with loopback as its only interface. Enumeration
passed: the USB host side created a UAC2 ALSA card with playback and capture
PCMs, and an NCM interface. The test never assigned an NCM address or sent
network traffic. A second explicitly requested test used only generated WAV
tones, with no physical microphone, speaker, USB device, Mac, or external
network. Both synthetic PCM directions failed with ALSA I/O errors. The kernel
logged repeated `usb usb1: Not yet implemented`; source inspection traced this
message to `vhci_get_frame_number()` returning 0 in Linux 6.12. This is
suggestive of a VHCI isochronous scheduling limitation, but it is not
established as the sole cause. Treat this run as composite enumeration
evidence only, not as a working audio data-path test. `snd-aloop` verifies
local ALSA routing only; it cannot substitute for USB isochronous transport.

The test script is [`test-usbip-loopback.sh`](test-usbip-loopback.sh). Run it
only inside a private network namespace, for example:

```sh
sudo unshare -n -- ./test-usbip-loopback.sh
```

The script refuses non-loopback interfaces and a port-3240 listener, creates a
unique temporary directory under `/work/audio` (override the parent with
`AUDIO_TEST_WORK_BASE`), and removes its gadget, listener, modules it loaded,
and test files on exit. `--audio-test` explicitly opts into generated-tone
PCM transfers; `KEEP_AUDIO_TEST_FILES=1` preserves that run's files for review.
Even with that option, the current Debian USB/IP VHCI path did not pass PCM
transfer verification. The dummy_hcd and USB/IP results do not establish
whether UAC2 works on Akita's DWC3 controller.

For a compiled Akita support check, add `CONFIG_USB_CONFIGFS_F_UAC2=y` to the
candidate kernel config and verify the resulting `.config` has it enabled.
Kconfig selects `USB_F_UAC2`, `USB_U_AUDIO`, and `SND_PCM` from this option;
the existing config already has gadget/configfs/composite and sound support.
This is a compile-support check only, not a claim that DWC3 role setup or the
live composite gadget has been tested.
