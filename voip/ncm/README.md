# Opus call over emulated USB NCM

`test-usb-ncm-opus.sh` combines the project configfs NCM gadget recipe with
the file-backed Baresip Opus setup. It requires root in a disposable Debian
Linux VM with `dummy_hcd`, configfs, `cdc_ncm`, Baresip and its `opus`,
`aufile`, `sndfile`, `account`, `menu`, and `uuid` modules, plus Python 3,
`espeak-ng`, and SoX.

Run it in a VM with no USB controller or device passed through:

```sh
sudo VOIP_NCM_DIR="$HOME/.local/state/akita-voip/ncm" \
  ./voip/ncm/test-usb-ncm-opus.sh
```

The script refuses an existing UDC and checks that `dummy_hcd` exposes only
`dummy_udc.0`. It builds one configfs NCM gadget, moves only the two newly
created NCM data interfaces into fresh namespaces, assigns `169.254.42.1/16`
and `.2/16`, and confirms there are no default routes. It makes a direct SIP
call between two Baresip clients using 48 kHz mono Opus configured for 16
kbit/s CBR. Both transmit sources and receive captures are WAV files; no
microphone or external SIP account is used.

While the call is active, the test sends an 8 MiB deterministic synthetic
maintenance payload across the same NCM link and checks its SHA-256. The
validator checks the negotiated codec, private SDP peer addresses, decoded
audio at both endpoints, and a distinct peer DTMF marker in each direction.
Logs, synthetic WAVs, and the generated payload remain under the private
`VOIP_NCM_DIR/results/` directory. The script removes the namespaces, gadget,
and modules it loaded on exit. It does not model a physical USB-C/role swap,
phone audio routing, a real modem, or field-network performance.
