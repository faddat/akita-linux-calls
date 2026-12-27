#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Run in an empty directory outside the repository. Does not execute upstream code.
set -euo pipefail
umask 077
src=$(dirname "$(realpath "$0")")
kernel=03014b76eb5179e5058bca601d03c3125556d1b6
mobile=a82ee83a248784fe6cb8bd1c4b726eae1473d6e9
fetch() {
  local url=$1 sum=$2 out=$3
  if [[ ! -e $out ]]; then
    curl --fail --location --proto '=https' --proto-redir '=https' --retry 3 \
      --output "$out.part" "$url"
    printf '%s  %s\n' "$sum" "$out.part" | sha256sum -c -
    mv "$out.part" "$out"
  fi
  printf '%s  %s\n' "$sum" "$out" | sha256sum -c -
}
fetch "https://codeload.github.com/omamobile/linux-omamobile/tar.gz/$kernel" \
  30996f53a04af0dca9f90a74c7bc95ba992caec6d3dd7d1363a201c31db6d703 "linux-$kernel.tar.gz"
for_mobile=https://raw.githubusercontent.com/omamobile/omamobile/$mobile
fetch "$for_mobile/kernel/configs/omamobile.config" \
  68296920ce0b2c5a9bfca2aa1c61315bb1886783a0d89237821cd7edff1eece6 omamobile.config
fetch "$for_mobile/device/akita/kernel.config" \
  ecb84877997b7ca9549c133fa5e53e1b25ab17528edaa3c79d3b943ced5d676b kernel.config
install -m 600 "$src/ram.config" ram.config
mkdir linux
tar -xf "linux-$kernel.tar.gz" --strip-components=1 -C linux
