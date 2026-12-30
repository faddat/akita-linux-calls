#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Run as root in a disposable ARM64 Linux VM. No phone or loop devices.
# Copy only a freshly provisioned, trusted, unmounted Manjaro ARM filesystem.
set -euo pipefail
# The private parent remains 0700. Installed system files must also work
# for the non-root Phosh seat when a caller uses a restrictive umask.
umask 022
[[ $# -ge 2 && $# -le 5 && $EUID -eq 0 && $(uname -m) = aarch64 ]] || {
  echo "Usage as root: $0 MANJARO_DIR NEW_STAGE_DIR [PRIVATE_WIFI_DIR [PRIVATE_BT_DIR [VERIFIED_REGDB_DIR]]]" >&2
  exit 1
}
src=$(dirname "$(realpath "$0")")
base=$(realpath "$1")
out=$(realpath -m "$2")
[[ $base != / && $out != "$base" && $out != "$base"/* && ! -e $out ]]
grep -Eq '^ID="?manjaro-arm"?$' "$base/usr/lib/os-release"
if findmnt -rn -o TARGET | grep -F "$base/"; then
  echo "Unmount the source's nested filesystems first." >&2
  exit 1
fi
mkdir -m 700 "$out"
r=$out/root
install -d -m 0755 "$r"
# No host identities, signing material, connection histories, caches or devices.
rsync -aHx --numeric-ids --no-devices --no-specials \
  --exclude='/dev/*' --exclude='/sys/*' --exclude='/proc/*' --exclude='/run/*' \
  --exclude='/tmp/*' --exclude='/root/*' --exclude='/home/*' --exclude='/boot/*' \
  --exclude='/var/log/*' --exclude='/var/cache/*' --exclude='/var/tmp/*' \
  --exclude='/var/lib/systemd/random-seed' --exclude='/var/lib/dbus/machine-id' \
  --exclude='/var/lib/NetworkManager/*' --exclude='/var/lib/iwd/*' \
  --exclude='/etc/NetworkManager/system-connections/*' --exclude='/etc/wpa_supplicant/*.conf' \
  --exclude='/etc/machine-id' --exclude='/etc/resolv.conf' --exclude='/etc/ssh/ssh_host_*' \
  --exclude='/etc/pacman.d/gnupg/*' --exclude='/usr/lib/modules/*' \
  --exclude='/usr/lib/firmware/*' "$base/" "$r/"
for d in dev proc sys run root etc usr var; do [[ -d $r/$d && ! -L $r/$d ]]; done
for bin in systemctl sshd ip baresip python3 phoc; do test -x "$r/usr/bin/$bin"; done
install -m 444 /dev/null "$r/etc/machine-id"
install -m 644 /dev/null "$r/etc/resolv.conf"
printf 'akita-lab\n' >"$r/etc/hostname"
printf '127.0.0.1 localhost akita-lab\n::1 localhost\n' >"$r/etc/hosts"
printf 'LANG=C.UTF-8\n' >"$r/etc/locale.conf"
# Manjaro's minimal glibc lacks a generated UTF-8 locale and often lacks gzip.
gzip -cd "$r/usr/share/i18n/charmaps/UTF-8.gz" >"$r/tmp/UTF-8"
chroot "$r" /usr/bin/localedef --no-archive -i C -f /tmp/UTF-8 C.UTF-8
unlink "$r/tmp/UTF-8"
# The minimal distribution tarball can have an empty password. Lock it.
chroot "$r" /usr/bin/usermod -L root
chroot "$r" /usr/bin/useradd -m -U -u 1000 -G audio,render,video -s /bin/bash handset
chroot --userspec=1000:1000 "$r" /bin/sh -ec '
  . /etc/locale.conf
  test "$(LANG=$LANG locale charmap)" = UTF-8
  test -r /etc/hostname
'
awk -F: '$2 == "" {print "Empty password for",$1; bad=1} END {exit bad}' "$r/etc/shadow"
install -Dm755 "$src/akita-access" "$r/usr/local/lib/akita/akita-access"
units=$r/etc/systemd/system
install -Dm644 "$src/akita-access.service" "$units/akita-access.service"
install -d "$units/multi-user.target.wants"
ln -s ../akita-access.service "$units/multi-user.target.wants/akita-access.service"
ln -sfn /usr/lib/systemd/system/multi-user.target "$units/default.target"
# No network autoconfiguration before the operator chooses a test.
for unit in NetworkManager.service ModemManager.service systemd-networkd.service \
           wpa_supplicant.service sshd.service sshd.socket systemd-resolved.service; do
  ln -sfn /dev/null "$units/$unit"
done
install -d "$r/etc/NetworkManager/conf.d"
printf '[keyfile]\nunmanaged-devices=except:type:wifi\n' >"$r/etc/NetworkManager/conf.d/90-ram-lab.conf"
install -d "$r/etc/modprobe.d"
printf 'blacklist pcie_gs201\nblacklist brcmfmac\nblacklist phy_zuma_pcie\n' >"$r/etc/modprobe.d/akita-lab.conf"
printf 'blacklist hci_uart\nblacklist btbcm\n' >>"$r/etc/modprobe.d/akita-lab.conf"
# Preserve Akita's upstream MAX77759 child-driver exclusions. The core
# and gauge remain eligible. The lab never asks to set charge limits or
# to take over the Type-C port from the bootloader.
printf 'blacklist %s\n' max77759_charger tcpci_maxim gpio_max77759 nvmem_max77759 \
  >"$r/etc/modprobe.d/akita-max77759.conf"
if [[ $# -ge 3 ]]; then
  python3 -I "$src/firmware.py" "$r" "${@:3}"
fi
case ${AKITA_DESKTOP:-} in
  apps)
    python3 -I -B "$src/apps/profile.py" "$r"
    if [[ $# == 5 ]]; then
      install -Dm755 "$src/../wifi/mobile/akita_wifi.py" "$r/usr/local/bin/akita-mobile-wifi"
    fi
    ;;
  '')
    if [[ ${AKITA_CHAT_BINARY+x} || ${AKITA_CHAT_SHA256+x} || ${AKITA_SAMPLE_DIR+x} ]]; then
      echo 'Set AKITA_DESKTOP=apps for chat or media.' >&2
      exit 1
    fi
    ;;
  *) echo 'Unknown AKITA_DESKTOP' >&2; exit 1 ;;
esac
chroot "$r" /usr/bin/pacman -Q >"$out/packages.txt"
echo "Staged $(wc -l < "$out/packages.txt") packages, no active network management."
