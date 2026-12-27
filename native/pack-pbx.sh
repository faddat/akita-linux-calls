#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
set -euo pipefail
umask 077

usage() {
  echo "usage: pack-pbx.sh /absolute/extracted/debian-root /absolute/new/private-output-dir" >&2
  exit 2
}
[[ $# == 2 ]] || usage
src=$1
out=$2
[[ $EUID != 0 && $src == /* && $src != / && -d $src && ! -L $src ]] || {
  echo "refusing unexpected or symlinked Debian package root: $src" >&2; exit 2;
}
[[ $(realpath -e -- "$src") == "$src" ]] || { echo 'source root must be canonical' >&2; exit 2; }
[[ $(uname -m) == aarch64 ]] || { echo 'requires an ARM64 builder' >&2; exit 2; }
[[ -r /etc/os-release ]] || { echo 'cannot identify builder OS' >&2; exit 2; }
grep -qx 'ID=debian' /etc/os-release && grep -qx 'VERSION_ID="13"' /etc/os-release || {
  echo 'requires Debian 13 builder userspace' >&2; exit 2;
}
[[ $out == /* && $out != / && ! -e $out && ! -L $out ]] || {
  echo 'output must be an absolute, fresh, non-symlink path' >&2; exit 2;
}
out_parent=$(dirname -- "$out")
[[ $out != "$src"/* && -d $out_parent && -O $out_parent && \
   $(stat -c %a -- "$out_parent") == 700 && $(realpath -e -- "$out_parent") == "$out_parent" ]] || {
  echo 'Use a canonical, private output parent you own (mode 0700) outside the source tree' >&2; exit 2;
}

modules=(sl maxfwd tm rr pv textops siputils auth db_sqlite auth_db usrloc registrar xlog)
package_files=(usr/sbin/kamailio)
for module in "${modules[@]}"; do
  package_files+=("usr/lib/aarch64-linux-gnu/kamailio/modules/$module.so")
done
builder_files=(
  ld-linux-aarch64.so.1
  libc.so.6
  libm.so.6
  libsqlite3.so.0
)

for rel in "${package_files[@]}"; do
  [[ -f $src/$rel && ! -L $src/$rel && $(realpath -e -- "$src/$rel") == "$src/$rel" ]] || {
    echo "missing, linked or non-regular package file: $rel" >&2; exit 1;
  }
done
for name in "${builder_files[@]}"; do
  path=/usr/lib/aarch64-linux-gnu/$name
  [[ -f $path && -r $path ]] || { echo "missing builder runtime file: $path" >&2; exit 1; }
done

mkdir -m 0700 -- "$out"
out_created=1
scratch=
cleanup() {
  status=$?
  if [[ -n $scratch && -d $scratch ]]; then rm -rf -- "$scratch"; fi
  if (( status != 0 && out_created )); then rm -rf -- "$out"; fi
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM
install -D -m 0700 -- "$src/usr/sbin/kamailio" "$out/usr/sbin/kamailio"
for module in "${modules[@]}"; do
  rel="usr/lib/aarch64-linux-gnu/kamailio/modules/$module.so"
  install -D -m 0600 -- "$src/$rel" "$out/$rel"
done
for name in "${builder_files[@]}"; do
  # Debian's loader and SONAME entries may be symlinks. Copy their resolved
  # ELF objects to the requested top-level names.
  mode=0600
  [[ $name == ld-linux-aarch64.so.1 ]] && mode=0700
  install -D -m "$mode" -- "$(realpath -e -- "/usr/lib/aarch64-linux-gnu/$name")" "$out/$name"
done

scratch=$(mktemp -d "${TMPDIR:-/tmp}/pbx-runtime-check.XXXXXXXX")
chmod 0700 "$scratch"
runtime=$scratch/runtime
mkdir -m 0700 "$runtime"
for rel in "${package_files[@]}"; do
  mode=0600
  [[ $rel == usr/sbin/kamailio ]] && mode=0700
  install -D -m "$mode" -- "$out/$rel" "$runtime/$rel"
done
for name in "${builder_files[@]}"; do
  mode=0600
  [[ $name == ld-linux-aarch64.so.1 ]] && mode=0700
  install -m "$mode" -- "$out/$name" "$runtime/$name"
done

loader=$runtime/ld-linux-aarch64.so.1
check_elf() {
  local rel=$1 listing resolved
  listing=$(cd "$scratch" && env -i PATH=/usr/bin:/bin \
    "$loader" --inhibit-cache --library-path "$runtime" --list "$runtime/$rel" 2>&1) || {
      echo "loader dependency check failed: $rel" >&2
      echo "$listing" >&2
      return 1
    }
  while IFS= read -r line; do
    [[ $line == *"=>"* ]] || continue
    resolved=${line#*=> }
    resolved=${resolved%% (*}
    [[ $resolved == "$runtime"/* ]] || {
      echo "dependency escaped the isolated runtime for $rel: $line" >&2; return 1;
    }
  done <<<"$listing"
}
check_elf usr/sbin/kamailio
for module in "${modules[@]}"; do
  check_elf "usr/lib/aarch64-linux-gnu/kamailio/modules/$module.so"
done

version=$(cd "$scratch" && env -i PATH=/usr/bin:/bin \
  "$loader" --inhibit-cache --library-path "$runtime" \
  "$runtime/usr/sbin/kamailio" --version 2>&1)
grep -Eq 'version: kamailio 6\.0\.1([[:space:]]|$)' <<<"$version" || {
  echo 'staged runtime is not the expected Kamailio 6.0.1 fixture' >&2
  echo "$version" >&2
  exit 1
}

(
  cd "$out"
  printf '%s\n' "${builder_files[@]}" "${package_files[@]}" | LC_ALL=C sort | \
    while IFS= read -r rel; do sha256sum -- "$rel"; done
) > "$out/SHA256SUMS"
chmod 0600 "$out/SHA256SUMS"

printf 'verified Kamailio 6.0.1; 18 allowlisted runtime files; all ELF dependencies resolved inside scratch runtime\n'
du -sh -- "$out"
