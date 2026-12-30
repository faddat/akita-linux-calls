#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Arguments: staged root directory, kernel build directory, fresh .sqfs output.
set -euo pipefail
umask 022
[[ $# = 3 && $EUID -eq 0 && ! -e $3 ]] || exit 1
src=$(dirname "$(realpath "$0")")
r=$(realpath "$1")/root
build=$(realpath "$2")
release=$(cat "$build/kernel-out/include/config/kernel.release")
[[ $release =~ ^[A-Za-z0-9.+_-]+$ && $r != / && -e $r/etc/systemd/system/akita-access.service ]]
target=$r/usr/lib/modules/$release
test -f "$build/modules/lib/modules/$release/modules.dep"
mkdir -p "$target"
rsync -a --chown=0:0 --chmod=go-w --exclude=/build --exclude=/source "$build/modules/lib/modules/$release/" "$target/"
depmod -b "$r" "$release"
if find "$target" -type f \( ! -uid 0 -o -perm /022 \) -print -quit | grep -q .; then
  echo "Unexpected module ownership or permissions" >&2
  exit 1
fi
for driver in brcmfmac pcie_gs201 phy_zuma_pcie snd-aloop snd-usb-audio; do
  modinfo -b "$r" -k "$release" -F filename "$driver" >/dev/null
done
for script in "$src"/../dialer/*.py; do
  install -Dm644 "$script" "$r/usr/local/lib/akita/dialer/$(basename "$script")"
done
install -Dm755 "$src/../audio/tools/alsa_readiness.py" "$r/usr/local/bin/akita-audio-status"
install -Dm755 "$src/../audio/tools/usb_headset_readiness.py" "$r/usr/local/bin/akita-headset-status"
install -Dm755 "$src/../display/diagnose.py" "$r/usr/local/bin/akita-display-status"
install -Dm755 "$src/../cellular/readiness.py" "$r/usr/local/bin/akita-cellular-status"
install -Dm755 "$src/../wifi/akita_wifi.py" "$r/usr/local/bin/akita-wifi-status"
install -Dm644 "$src/connector.py" "$r/usr/local/lib/akita/connector.py"
install -Dm755 "$src/start_seat.py" "$r/usr/local/bin/akita-start-seat"
install -Dm755 "$src/lab-ui" "$r/usr/local/bin/akita-lab-ui"
install -Dm755 "$src/akita-dialer" "$r/usr/local/bin/akita-dialer"
install -Dm644 "$src/akita-dialer.desktop" "$r/usr/share/applications/org.akita.Calls.desktop"
umask 077
# Refuse stale Iroh files and roll back optional additions after packing.
python3 -I "$src/stage-iroh.py" mksquashfs "$r" "$3" -noappend -no-progress -comp zstd -Xcompression-level 7 -b 262144 -processors "${JOBS:-2}"
sha256sum "$3"
