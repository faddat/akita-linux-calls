#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Offline host fixture tests. No guest, live interfaces or connected phone.
set -euo pipefail
cd "$(dirname "$0")"
python=${PYTHON:-python3}
"$python" -m unittest -q test_port
for suite in audio/tests boot/tests boot/owner cellular/tests dialer/tests display/tests recovery/tests wifi native/tests power iroh/tests iroh/chat/linux/tests iroh/chat/tests/peer_lab iroh/chat/tests/peer_lab/vm husky/boot komodo/boot; do
  echo "$suite"
  "$python" -m unittest discover -s "$suite" -q
done
for src in native/akita-access native/akita-dialer native/{init,receive,lab-ui} \
           audio/headset-lab/init native/compact/init native/compact/wlan/sim/init iroh/chat/tests/peer_lab/vm/init \
           iroh/chat/apple/build.sh iroh/chat/apple/xcode/*.sh \
           native/*.sh native/compact/*.sh display/*.sh kernel/*.sh rootfs/*.sh voip/scripts/*.sh audio/usb-gadget/*.sh \
           husky/kernel/*.sh komodo/kernel/*.sh komodo/peripherals/*.sh \
           iroh/build/*.sh iroh/relay/*.sh cellular/*.sh cellular/*/*.sh audio/capture/*.sh voip/ncm/*.sh wifi/usb-ncm/*.sh; do
  case "$(head -n1 "$src")" in
    *bash*) bash -n "$src" ;;
    *) sh -n "$src" ;;
  esac
done
