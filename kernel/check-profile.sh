#!/usr/bin/env bash
# Check a final arm64 .config for the documented Omamobile Akita profile.
set -euo pipefail

usage() {
  echo "Usage: $0 FINAL_CONFIG [LINUX_SOURCE_TREE]" >&2
  echo "FINAL_CONFIG is the .config after defconfig, Omamobile fragments, and olddefconfig." >&2
}

if [[ $# -lt 1 || $# -gt 2 ]]; then
  usage
  exit 2
fi

config=$1
source_tree=${2:-}
if [[ ! -r $config ]]; then
  echo "ERROR: cannot read config: $config" >&2
  exit 2
fi

value_of() {
  local symbol=$1 line
  line=$(awk -v key="$symbol" 'index($0, key "=") == 1 { value=substr($0, length(key) + 2); found=1 } END { if (!found) exit 1; print value }' "$config") || {
    if grep -Fqx "# $symbol is not set" "$config"; then
      printf 'n'
    else
      printf 'missing'
    fi
    return
  }
  printf '%s' "$line"
}

errors=0
check() {
  local symbol=$1 expected=$2 got
  got=$(value_of "$symbol")
  if [[ $got == "$expected" ]]; then
    printf 'OK   %-39s %s\n' "$symbol" "$got"
  else
    printf 'FAIL %-39s expected %s, got %s\n' "$symbol" "$expected" "$got"
    errors=$((errors + 1))
  fi
}

# Platform, storage-independent boot display, board touch, and PCIe Wi-Fi.
check CONFIG_ARCH_EXYNOS y
check CONFIG_DRM_SIMPLEDRM y
check CONFIG_TOUCHSCREEN_GOODIX_BERLIN_SPI m
check CONFIG_PCIE_GS201 m
check CONFIG_PHY_ZUMA_PCIE m
check CONFIG_BRCMFMAC m
check CONFIG_BRCMFMAC_PCIE y

# USB-C data role, NCM network gadget and ACM serial gadget.
check CONFIG_TYPEC y
check CONFIG_USB_ROLE_SWITCH y
check CONFIG_USB_DWC3 y
check CONFIG_USB_DWC3_DUAL_ROLE y
check CONFIG_USB_GADGET y
check CONFIG_USB_CONFIGFS y
check CONFIG_USB_CONFIGFS_NCM y
check CONFIG_USB_CONFIGFS_ACM y

# USB audio host (a USB headset/DAC), independent of the phone's AoC audio.
check CONFIG_SND_USB_AUDIO m

if [[ -n $source_tree ]]; then
  for file in \
    arch/arm64/boot/dts/exynos/google/zuma-akita.dts \
    drivers/net/wireless/broadcom/brcm80211/brcmfmac/pcie.c \
    drivers/input/touchscreen/goodix_berlin_spi.c; do
    if [[ -r $source_tree/$file ]]; then
      printf 'OK   source file present: %s\n' "$file"
    else
      printf 'FAIL source file missing: %s\n' "$file"
      errors=$((errors + 1))
    fi
  done

  if [[ -r $source_tree/drivers/gpu/drm/panel/panel-google-ak3b.c ]]; then
    check CONFIG_DRM_PANEL_GOOGLE_AK3B m
    check CONFIG_DRM_GS_DECON m
  else
    printf 'INFO AK3B panel driver is absent; simpledrm is the available display path.\n'
  fi

  if [[ -r $source_tree/arch/arm64/boot/dts/exynos/google/zuma.dtsi ]] &&
     grep -Eq 'dr_mode[[:space:]]*=[[:space:]]*"peripheral"' \
       "$source_tree/arch/arm64/boot/dts/exynos/google/zuma.dtsi"; then
    printf 'INFO Akita USB DT is peripheral-only; dual-role Kconfig does not enable USB host mode.\n'
  fi
fi

if (( errors )); then
  printf '\nProfile check failed: %d required item(s) differ.\n' "$errors" >&2
  exit 1
fi
printf '\nProfile check passed for the checked symbols. Firmware and hardware operation are separate checks.\n'
