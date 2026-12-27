#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# VM-only test of whether dummy_hcd can bind UAC2+NCM.
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
	printf 'Run as root inside a private network and mount namespace.\n' >&2
	exit 2
fi
if [[ $(readlink /proc/self/ns/net) == $(readlink /proc/1/ns/net) || \
	  $(readlink /proc/self/ns/mnt) == $(readlink /proc/1/ns/mnt) ]]; then
	printf 'Refusing: enter new network and mount namespaces first.\n' >&2
	exit 2
fi

interfaces=$(ip -o link show | awk -F': ' '$2 !~ /^lo([:@]|$)/ { print $2 }')
if [[ -n $interfaces ]]; then
	printf 'Refusing: namespace has non-loopback interfaces: %s\n' "$interfaces" >&2
	exit 2
fi
if ip -4 route show default | grep -q . || ip -6 route show default | grep -q .; then
	printf 'Refusing: namespace has a default route.\n' >&2
	exit 2
fi

gadget=/sys/kernel/config/usb_gadget/akita_uac2_ncm_dummy_test
if [[ -e /sys/class/udc/dummy_udc.0 || -e $gadget ]]; then
	printf 'Refusing: a dummy UDC or test gadget already exists.\n' >&2
	exit 2
fi

loaded=()
mounted_configfs=0
bound=0
load_module() {
	local name=$1
	if ! grep -q "^${name//-/_} " /proc/modules; then
		modprobe "$name"
		loaded+=("$name")
	fi
}
cleanup() {
	set +e
	if [[ $bound == 1 && -d $gadget ]]; then echo '' > "$gadget/UDC"; fi
	if [[ -d $gadget ]]; then
		rm -f "$gadget/configs/c.1/uac2.usb0" "$gadget/configs/c.1/ncm.usb0"
		rmdir "$gadget/functions/uac2.usb0" "$gadget/functions/ncm.usb0" 2>/dev/null
		rmdir "$gadget/configs/c.1/strings/0x409" "$gadget/configs/c.1/strings" "$gadget/configs/c.1" 2>/dev/null
		rmdir "$gadget/strings/0x409" "$gadget/strings" "$gadget" 2>/dev/null
	fi
	for ((i=${#loaded[@]}-1; i>=0; i--)); do modprobe -r "${loaded[i]}" 2>/dev/null; done
	if [[ $mounted_configfs == 1 ]]; then umount /sys/kernel/config; fi
}
trap cleanup EXIT INT TERM

ip link set lo up
mount --make-rprivate /
if ! grep -q ' /sys/kernel/config configfs ' /proc/mounts; then
	mount -t configfs configfs /sys/kernel/config
	mounted_configfs=1
fi

# All controllers and functions below are virtual and remain in this VM.
load_module dummy_hcd
load_module libcomposite
load_module usb_f_uac2
load_module usb_f_ncm

mkdir "$gadget"
echo 0x1d6b > "$gadget/idVendor"
echo 0x0104 > "$gadget/idProduct"
echo 0x0200 > "$gadget/bcdUSB"
echo 0x0100 > "$gadget/bcdDevice"
mkdir -p "$gadget/strings/0x409" "$gadget/configs/c.1/strings/0x409"
echo 0000000000000001 > "$gadget/strings/0x409/serialnumber"
echo 'Linux Virtual Test' > "$gadget/strings/0x409/manufacturer"
echo 'UAC2 and NCM virtual test' > "$gadget/strings/0x409/product"
echo 'No physical USB' > "$gadget/configs/c.1/strings/0x409/configuration"
echo 100 > "$gadget/configs/c.1/MaxPower"

mkdir "$gadget/functions/uac2.usb0"
echo 3 > "$gadget/functions/uac2.usb0/c_chmask"
echo 48000 > "$gadget/functions/uac2.usb0/c_srate"
echo 2 > "$gadget/functions/uac2.usb0/c_ssize"
echo 3 > "$gadget/functions/uac2.usb0/p_chmask"
echo 48000 > "$gadget/functions/uac2.usb0/p_srate"
echo 2 > "$gadget/functions/uac2.usb0/p_ssize"
echo 0 > "$gadget/functions/uac2.usb0/c_mute_present"
echo 0 > "$gadget/functions/uac2.usb0/p_mute_present"

mkdir "$gadget/functions/ncm.usb0"
echo 02:00:00:00:00:01 > "$gadget/functions/ncm.usb0/dev_addr"
echo 02:00:00:00:00:02 > "$gadget/functions/ncm.usb0/host_addr"
ln -s "$gadget/functions/uac2.usb0" "$gadget/configs/c.1/uac2.usb0"
ln -s "$gadget/functions/ncm.usb0" "$gadget/configs/c.1/ncm.usb0"

if bind_error=$(echo dummy_udc.0 > "$gadget/UDC" 2>&1); then
	bound=1
	printf 'UAC2+NCM composite bound to dummy_hcd; no PCM stream was started.\n'
	printf 'Further isochronous PCM transport still needs a dedicated test.\n'
else
	printf 'UAC2+NCM composite bind failed on dummy_hcd as expected.\n'
	printf '%s\n' "$bind_error"
fi
