# Pixel 8a Wi-Fi on native Manjaro

For the compact, self-contained root use the [on-device Wi-Fi
panel](../native/compact/wlan/). For the larger apps root with private
administration over USB, see the [desktop helper](mobile/). Both still
need a physical network test.

A [physical 8a](../docs/AKITA-HARDWARE.md) trained the PCIe link, loaded
the owner firmware and registered a blocked wireless interface. That test
stopped before scanning or joining a network. See the [signed database
recipe](REGDB.md) for the regulatory files that the base root lacked.
The [optional Wi-Fi helper](mobile/) is specific to an owner-provisioned
Akita RAM desktop. It keeps the USB link separate and requires a manual
opt-in. Association, DHCP and DNS are still unverified on this device.

The Pixel 8a uses a Broadcom BCM4383 A3 Wi-Fi device on `pcie_1` (PCI ID
`14e4:4449`). The merged Omamobile kernel change is `ddf85b3` (board file
change `723868c`), tested on Linux `7.3.0-rc6-omamobile-push1-g723868c4228c`.
An akita bring-up later reported Wi-Fi working on kernel source `03014b76e`
with firmware `20.25.929.120`. Kernel support needed for the native setup is:

- `phy_zuma_pcie` and `pcie_gs201` for the Zuma PCIe PHY and host
- `brcmfmac_wcc` and `brcmfmac` for the Broadcom device
- a PCIe `wifi@0,0` child using `compatible = "pci14e4,4449"`, board type
  `google,zuma-akita`, Gen2 x1, ASPM L0s/L1 disabled, the stock pin mapping
  (WL_REG_ON `gph3-4`, device wake `gph3-5`, host wake `gpa5-1`), and a 16 MiB
  restricted Wi-Fi DMA pool below 4 GiB in the akita tree
- normal Linux PCI, firmware-loader, cfg80211, mac80211, and NetworkManager
  support

The compiled `7.3.0-rc6-akita-lab2-03014b76` config has
`CONFIG_BRCMFMAC=m`, `CONFIG_BRCMFMAC_PCIE=y`, `CONFIG_BRCMUTIL=m`,
`CONFIG_CFG80211=m`, `CONFIG_MAC80211=m`, `CONFIG_PCIE_GS201=m`,
`CONFIG_PHY_ZUMA_PCIE=m`, and the required restricted-DMA and firmware-loader
options enabled. The compiled Akita DTB points `pci14e4,4449` at that host and
references its 16 MiB Wi-Fi DMA pool below 4 GiB. Linux's BCM4383 PCI table
matches that ID and selects WCC seed support (`brcmfmac_wcc`). The local
`omamobile-device-akita` package has USB unmanaged and Wi-Fi power-save
NetworkManager settings, but it has no Akita Wi-Fi module blacklist or guarded
start service. A package-provided controlled Wi-Fi bring-up path is therefore
not present; the runtime check stays read-only until an operator-controlled
loading path is separately established.

For Bluetooth, the DT's enabled `brcm,bcm4383-bt` child sits on the enabled
Zuma UART at 3 Mbaud. The config includes `CONFIG_BT=m`, `CONFIG_BT_BREDR=y`,
and the HCI UART SERDEV/H4/BCM options; the HCI UART BCM driver binds the
controller and requests `brcm/BCM.google,zuma-akita.hcd`. `CONFIG_BT_RFCOMM`
is not set, which leaves HFP call-control support absent even if the
controller firmware loads. `CONFIG_BT_LE` is also not enabled, so Bluetooth
LE accessories are unavailable in this config.

The stock `vendor.img` supplies four Wi-Fi files selected specifically for
the BCM4383 A3. `stage_firmware.py` extracts them from the owner's image into
the requested local directory and renames them to the board-specific paths
requested by `brcmfmac`. It never writes to the input image and this project
does not distribute the proprietary files.

On Manjaro, install `7zip`, then run the script with the factory image ZIP
and a new, private output directory. The same command accepts an extracted
raw `vendor.img`:

```sh
python3 wifi/stage_firmware.py \
  /path/to/image-akita-cp4a.261205.008.b2.zip \
  /path/to/private/akita-wifi-firmware
cd /path/to/private/akita-wifi-firmware
sha256sum -c MANIFEST.sha256
sudo cp -a brcm /usr/lib/firmware/updates/
```

The staging run verifies file hashes; loading Wi-Fi on a phone still requires
a kernel built with the support above. The extracted firmware binary
identifies as `20.25.929.120 (g929dded)`.

Manjaro's NetworkManager can enable Wi-Fi power save with this drop-in:

```ini
# /etc/NetworkManager/conf.d/20-wifi-powersave.conf
[connection]
wifi.powersave = 3
```

The setting takes effect on the next connection. Whether Wi-Fi survives
suspend on akita remains unverified by the upstream bring-up notes.

## Readiness and one-shot connection

`akita_wifi.py` defaults to a read-only report. It confirms the Akita device
tree, the BCM4383 PCI ID, its `brcmfmac` binding, the four board-specific
firmware files and NetworkManager's state for that Wi-Fi interface. It does
not scan, print access point names or MAC addresses, list saved profiles,
start NetworkManager or change device management. It never targets `usb0`,
`eth0`, `eth1`, LTE/WWAN or another PCI device.

Run it inside the Manjaro root to check the guest after staging firmware:

```sh
python3 /path/to/akita_wifi.py
```

The optional `--connect` mode requires a TTY and an already active
NetworkManager. It reads the network name without echo, creates a volatile
WPA-PSK profile bound only to the detected Akita interface, then uses
`nmcli --ask` for the password. NetworkManager marks the password
not-saved (`psk-flags=2`), disables autoconnect, avoids changing the default
route or DNS, and does not save the profile. If NetworkManager does not
support `connection add save no`, the command stops without falling back to
a persistent profile. This mode is limited to WPA-PSK networks and is not
part of the QEMU readiness check. See the [NetworkManager nmcli reference](https://networkmanager.pages.freedesktop.org/NetworkManager/NetworkManager/nmcli.html)
for `--ask` and unsaved connection profiles.

Run fixture-only source tests from the project root; they do not access a
network or invoke a real NetworkManager:

```sh
python3 -m unittest discover -s wifi -v
```

## Optional Bluetooth firmware staging

Akita's device tree declares `brcm,bcm4383-bt`; the Board tree documents the
driver-requested firmware path `brcm/BCM.google,zuma-akita.hcd`. The separate
`stage_bluetooth.py` tool copies the owner's stock `/vendor/firmware/brcm/BCM.hcd`
to that name in a private output directory. It does not print or inspect the
firmware contents and does not enable Bluetooth or pair devices.

```sh
python3 wifi/stage_bluetooth.py \
  /path/to/image-akita-cp4a.261205.008.b2.zip \
  /path/to/private/akita-bluetooth-firmware
cd /path/to/private/akita-bluetooth-firmware
sha256sum -c MANIFEST.sha256
```

An upstream Akita report observed the controller powered and scanning after
staging the owner's patch. Public device status still does not establish
headset audio. Bluetooth music (A2DP) is unverified on Akita; headset call
audio (HFP) also depends on the unimplemented SCO routing and working phone
audio path. The Wi-Fi/QEMU checks above never perform Bluetooth operations.

## Compiled baseline preflight

`akita_lab_preflight.py` compares a compiled kernel config and DTB with the
Akita package and the owner's private firmware staging roots. The report is
static: it invokes `fdtget` only, checks Kconfig/DT properties and file
availability, and never loads a module or activates a radio. Example:

```sh
python3 wifi/akita_lab_preflight.py \
  --config /path/to/build/kernel-out/.config \
  --dtb /path/to/build/kernel-out/arch/arm64/boot/dts/exynos/google/zuma-akita.dtb \
  --package-root /path/to/omamobile/packages/omamobile-device-akita \
  --firmware-root /path/to/private/firmware-validated \
  --firmware-root /path/to/private/bluetooth-validated
```

For this lab2 build, all required Wi-Fi and Bluetooth driver options and DT
properties matched, and all five private firmware files were present. The
report notes `CONFIG_BT_RFCOMM` and `CONFIG_BT_LE` are disabled; Bluetooth HFP
call control and LE accessories are therefore unavailable in this config.
Bluetooth A2DP has not been established by the
upstream Akita report. These static checks do not prove that the modules bind
or that radio operation works on a phone.

The configfs NCM link has a separate fully virtual check in
[wifi/usb-ncm](usb-ncm/README.md). It matched the Akita init descriptor and
passed a namespaced ping plus generated-file SHA-256 transfer over Linux NCM
on `dummy_hcd`. This validates the Linux gadget/network path while leaving
the Akita DWC3 and physical USB-C path untested.
