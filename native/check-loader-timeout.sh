#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Offline opt-in validation. Read the same Kbuild directory used by assembly.
set -euo pipefail
fail() { echo "Akita loader timeout refused, $*" >&2; exit 1; }
[[ $# == 1 && ${AKITA_LOADER_TIMEOUT:-} == 600 ]] || fail 'expected AKITA_LOADER_TIMEOUT=600 and a kernel.release path'
release=$(realpath "$1")
case "$(cat "$release")" in
  7.3.0-rc6-akita-lab2-03014b76|7.3.0-rc6-akita-lab2-03014b76-display330|7.3.0-rc6-akita-lab2-03014b76-display330-tmu) ;;
  *) fail 'unsupported Akita RAM release' ;;
esac
[[ $release == */include/config/kernel.release ]] || fail 'use include/config/kernel.release from a complete build'
out=${release%/include/config/kernel.release}
for option in ARM64 SYSFS OF_KOBJ EXYNOS_PMU REBOOT_MODE SYSCON_REBOOT_MODE; do
  grep -Fxq "CONFIG_$option=y" "$out/.config" || fail "CONFIG_$option must be built in"
done
grep -Fxq '# CONFIG_SCSI_UFSHCD is not set' "$out/.config" || fail 'expected the RAM-only storage policy'
dtb=$out/arch/arm64/boot/dts/exynos/google/zuma-akita.dtb
pmu=/soc@0/system-controller@15460000
mode=$pmu/reboot-mode
[[ $(fdtget -ts "$dtb" / compatible) == 'google,zuma-akita google,zuma' ]] || fail 'DTB identity'
[[ $(fdtget -ts "$dtb" "$pmu" compatible) == google,zuma-pmu ]] || fail 'PMU compatible'
[[ $(fdtget -ts "$dtb" "$mode" compatible) == syscon-reboot-mode ]] || fail 'reboot-mode compatible'
[[ $(fdtget -tx "$dtb" "$mode" offset) == 810 ]] || fail 'reboot-mode offset'
[[ $(fdtget -tx "$dtb" "$mode" mode-bootloader) == fc ]] || fail 'bootloader mode'
for node in "$pmu" "$mode"; do
  [[ $(fdtget -ts -d okay "$dtb" "$node" status) == okay ]] || fail 'disabled PMU or reboot-mode'
done
args=$(fdtget -ts "$dtb" /chosen bootargs)
count=0
read -ra words <<< "$args"
for word in "${words[@]}"; do
  case "$word" in
    reboot=warm) count=$((count+1)) ;;
    reboot=*|--) fail 'conflicting boot arguments' ;;
  esac
done
[[ $count == 1 ]] || fail 'expected one reboot=warm argument'
