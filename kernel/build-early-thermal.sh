#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Offline variant of the trusted, immutable #330 display-only build.
set -euo pipefail
umask 077
fail() { echo "ERROR: $*" >&2; exit 1; }
check_digest() {
  [[ $(sha256sum "$1" | cut -d' ' -f1) == "$2" ]] || fail "unexpected SHA-256 for $1"
}
[[ $EUID != 0 && $(uname -sm) == 'Linux aarch64' ]] || fail 'use the unprivileged ARM64 Linux builder'
jobs=${JOBS:-6}
[[ $jobs =~ ^[1-6]$ ]] || fail 'JOBS must be 1 through 6'
recipe=$(dirname "$(realpath "$0")")
base=$(realpath "${DISPLAY_BUILD:?set DISPLAY_BUILD to the validated display-only build}")
root=$(realpath -m "${VARIANT_ROOT:?set VARIANT_ROOT to a new private output path}")
src=$base/linux-omamobile-03014b76eb5179e5058bca601d03c3125556d1b6
out=$root/kernel-out
modules=$root/modules
dtb=arch/arm64/boot/dts/exynos/google/zuma-akita.dtb
old=7.3.0-rc6-akita-lab2-03014b76-display330
release=$old-tmu
config_sha=349e0c1a4eebd3ab1cd011585bb363cada5091b0b5aebd29386af1e40b05e578
dtb_sha=5fa98670efdc178071d11b089d6a97452d524b922a4e0e7c1bc20f1e34c16037
tmu=drivers/thermal/samsung/gs101_acpm_tmu
[[ -f $src/Makefile && ! -w $src ]] || fail 'expected immutable #330 source'
[[ $root != "$base"/* && ! -L $VARIANT_ROOT && ! -e $root ]] || fail 'refusing existing or nested output'
[[ $(clang --version) == *19.1.7* && $(ld.lld --version) == *19.1.7* ]] || fail 'expected LLVM and LLD 19.1.7'
check_digest "$base/out/.config" "$config_sha"
check_digest "$base/out/$dtb" "$dtb_sha"
check_digest "$src/$tmu.c" cf6b72fc60e72054807dd8dfcb41cbed11ef1896809eaa5e3d2fa7fb8b16b4a7
check_digest "$src/drivers/firmware/samsung/exynos-acpm-tmu.c" 42128b07ed033ce355f467312d9b3c99d66628c7d8644c4ef9c2dfe836866483
check_digest "$src/drivers/firmware/samsung/exynos-acpm.c" 48a824659c7cbdf14e8850f7a12848631a3eea894f2b5c8e29d1c069d5b62d03
mkdir -m 700 "$root"
cd "$root"
(( $(df -Pk . | awk 'END {print $4}') >= 3*1024*1024 )) || fail 'less than 3 GiB free'
mkdir "$out" "$modules"
export ARCH=arm64 LLVM=1 KBUILD_BUILD_USER=akita KBUILD_BUILD_HOST=offline
export KBUILD_BUILD_TIMESTAMP='2026-12-27 00:00:00 +0000' KCONFIG_NOTIMESTAMP=1
export PATH="$PATH:/usr/sbin:/sbin"
build() { make -C "$src" O="$out" -j"$jobs" "$@"; }

install -m 600 "$base/out/.config" "$out/.config"
"$src/scripts/kconfig/merge_config.sh" -m -O "$out" "$out/.config" "$recipe/early-thermal.config"
build olddefconfig
# A byte-exact comparison also guards all negative and modular policy choices.
sed -e 's/^CONFIG_GS101_ACPM_THERMAL=m$/CONFIG_GS101_ACPM_THERMAL=y/' \
    -e 's/^CONFIG_LOCALVERSION="-akita-lab2-03014b76-display330"$/CONFIG_LOCALVERSION="-akita-lab2-03014b76-display330-tmu"/' \
    "$base/out/.config" > expected.config
diff -u expected.config "$out/.config" || fail 'unexpected configuration changes'
for option in GS101_ACPM_THERMAL THERMAL_OF EXYNOS_ACPM_PROTOCOL MAILBOX EXYNOS_MBOX SRAM EXYNOS_ARM64_COMMON_CLK; do
  grep -Fxq "CONFIG_$option=y" "$out/.config" || fail "missing built-in $option"
done
"$src/scripts/diffconfig" "$base/out/.config" "$out/.config" | tee config.diff
build prepare
[[ $(cat "$out/include/config/kernel.release") == "$release" ]] || fail 'wrong kernel release'
build Image.gz exynos/google/zuma-akita.dtb modules
build INSTALL_MOD_PATH="$modules" INSTALL_MOD_STRIP=1 modules_install

cmp expected.config "$out/.config"
check_digest "$out/$dtb" "$dtb_sha"
installed=$modules/lib/modules/$release
[[ -s $installed/modules.dep && -s $out/arch/arm64/boot/Image ]] || fail 'missing modules.dep or Image'
# pack-root.sh preserves read permissions. Keep the parent private but make
# the installed subtree readable in the packed root without following build/.
find "$installed" -type d -exec chmod 755 {} +
find "$installed" -type f -exec chmod 644 {} +
for driver in "$tmu" drivers/firmware/samsung/acpm-protocol drivers/mailbox/exynos-mailbox; do
  grep -Fxq "kernel/$driver.ko" "$installed/modules.builtin" || fail "missing built-in $driver"
done
grep -w gs101_tmu_probe "$out/System.map" || fail 'missing TMU probe'
grep -aFq 'gs101_acpm_tmu.alias=of:N*T*Cgoogle,zuma-acpm-tmu' "$installed/modules.builtin.modinfo" || fail 'missing Zuma match'
list_modules() { (cd "$1/kernel" && find . -type f -name '*.ko*' | LC_ALL=C sort); }
list_modules "$base/modules/lib/modules/$old" | grep -Fxv "./$tmu.ko" > expected.modules
list_modules "$installed" > installed.modules
diff -u expected.modules installed.modules || fail 'unexpected module inventory'
[[ $(wc -l <installed.modules) == 1803 ]] || fail 'expected exactly 1803 installed modules'
panel=$installed/kernel/drivers/gpu/drm/panel/panel-google-ak3b.ko
[[ $(modinfo -F vermagic "$panel") == "$release "* ]] || fail 'wrong panel module release'
(( $(du -sk . | cut -f1) <= 34*1024*1024/10 )) || fail 'variant exceeds 3.4 GiB'
{
  echo "KERNELRELEASE=$release"
  echo "BASE_CONFIG_SHA256=$config_sha"
  echo "CONFIG_SHA256=$(sha256sum "$out/.config" | cut -d' ' -f1)"
  echo "IMAGE_SHA256=$(sha256sum "$out/arch/arm64/boot/Image" | cut -d' ' -f1)"
  echo "IMAGE_GZ_SHA256=$(sha256sum "$out/arch/arm64/boot/Image.gz" | cut -d' ' -f1)"
  echo "AKITA_DTB_SHA256=$dtb_sha"
  echo "INSTALLED_MODULES=$(wc -l <installed.modules)"
} | tee manifest.txt
echo 'PASS: compile and offline artifact checks only. No boot or thermal response tested.'
