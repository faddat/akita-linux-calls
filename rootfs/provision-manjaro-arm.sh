#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  cat <<'EOF'
Usage: sudo ./provision-manjaro-arm.sh base|ui|all|apps [--yes]

base installs networking, firmware, ALSA, Baresip and lab SSH packages.
ui installs the Phosh mobile shell, Phoc compositor and on-screen keyboard.
all installs both stages in one pacman transaction.
apps installs base, ui and the optional lab applications in one transaction.
--yes confirms the pacman transaction for automated rebuilds.
EOF
}

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "Run this script as root." >&2
  exit 1
fi

stage=${1:-}
case "$stage" in
  base|ui|all|apps) ;;
  *) usage >&2; exit 2 ;;
esac
confirm_args=()
if [[ ${2:-} == --yes ]]; then
  confirm_args+=(--noconfirm)
elif [[ -n ${2:-} ]]; then
  usage >&2
  exit 2
fi

if [[ "$(uname -m)" != aarch64 ]] || ! grep -qi manjaro /etc/os-release; then
  echo "Expected a native aarch64 Manjaro ARM system." >&2
  exit 1
fi

if ! grep -Eq '^[[:space:]]*SigLevel[[:space:]]*=[[:space:]]*Required([[:space:]]|$)' /etc/pacman.conf; then
  echo "pacman.conf does not require package signatures; stopping." >&2
  exit 1
fi

if [[ ! -s /etc/pacman.d/gnupg/pubring.gpg && ! -s /etc/pacman.d/gnupg/pubring.kbx ]]; then
  pacman-key --init
fi
pacman-key --populate archlinuxarm manjaro manjaro-arm

base_packages=(
  systemd dbus python openssh iproute2 iputils sed
  networkmanager wpa_supplicant linux-firmware
  alsa-lib alsa-utils baresip opus libsndfile
  binutils gzip fakeroot zstd make
)
ui_packages=(
  phosh phoc squeekboard gtk3 python-gobject
)
app_packages=(
  epiphany nautilus gnome-console phosh-mobile-settings gnome-control-center
  gnome-calculator gnome-text-editor gnome-notes chatty gnome-contacts
  gnome-maps gnome-calls snapshot loupe gnome-music clapper gnome-clocks
  gnome-calendar gnome-system-monitor gnome-characters noto-fonts ttf-khmer noto-fonts-emoji
  xdg-user-dirs gst-plugins-base gst-plugins-good gst-libav tracker3-miners
  xdg-desktop-portal-gtk
)

case "$stage" in
  base) packages=("${base_packages[@]}") ;;
  ui) packages=("${ui_packages[@]}") ;;
  all) packages=("${base_packages[@]}" "${ui_packages[@]}") ;;
  apps) packages=("${base_packages[@]}" "${ui_packages[@]}" "${app_packages[@]}") ;;
esac

# Keep the system update and package install in one supported pacman operation.
pacman -Syu --needed "${confirm_args[@]}" "${packages[@]}"

if [[ "$stage" == base || "$stage" == all || "$stage" == apps ]]; then
  systemctl enable NetworkManager.service
fi
if [[ "$stage" == ui || "$stage" == all || "$stage" == apps ]]; then
  systemctl enable seatd.service
fi

if [[ "$stage" == base || "$stage" == all || "$stage" == apps ]]; then
  for module in account menu uuid stdio g711 aufile sndfile alsa opus; do
    test -f "/usr/lib/baresip/modules/${module}.so" || {
      echo "Baresip module missing after installation: ${module}.so" >&2
      exit 1
    }
  done
fi

echo "Provisioning complete. Installed package versions:"
pacman -Q "${packages[@]}"
