#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build the GNSS package's Android/Bionic artifacts using public AOSP source
# and AOSP link-time symbol stubs, without the terms-gated Android NDK or
# extracted phone/vendor libraries.
set -Eeuo pipefail

usage() {
  cat >&2 <<'EOF'
Usage: build-gnss-bionic-open-source.sh OMAMOBILE_ROOT NEW_OUT_DIR

Run on Linux with bash, curl, tar, Python 3, make, clang and lld. The output
directory must not already exist. It receives all downloads, generated AOSP
link stubs, and the six GNSS prebuilt artifacts. OMAMOBILE_ROOT is read-only.
If OMAMOBILE_ROOT is a Git checkout, it must be clean at commit
a82ee83a248784fe6cb8bd1c4b726eae1473d6e9 for the GNSS and fingerprint paths.
EOF
}
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

[[ $# == 2 ]] || { usage; exit 2; }
repo=$(realpath "$1") || die "cannot resolve Omamobile source root: $1"
out=$(realpath -m "$2") || die "cannot resolve output path: $2"
[[ -f $repo/packages/omamobile-gnss/bionic/Makefile ]] || die "missing GNSS Bionic Makefile under $repo"
[[ -f $repo/fingerprint/shim/omamobile-fp-shim.c ]] || die "missing fingerprint shim source under $repo"
[[ ! -e $out ]] || die "output path already exists: $out"
source_commit=source-tree-without-git-metadata
if source_commit_probe=$(git -C "$repo" rev-parse HEAD 2>/dev/null); then
  source_commit=$source_commit_probe
  [[ $source_commit == a82ee83a248784fe6cb8bd1c4b726eae1473d6e9 ]] ||
    die "expected Omamobile source commit a82ee83a248784fe6cb8bd1c4b726eae1473d6e9, got $source_commit"
  [[ -z $(git -C "$repo" status --porcelain -- packages/omamobile-gnss fingerprint/shim) ]] ||
    die "GNSS or fingerprint shim source paths have working-tree changes"
fi

for tool in curl tar python3 make realpath sha256sum find sort xargs cut; do
  command -v "$tool" >/dev/null || die "required tool not found: $tool"
done
clang=${CLANG:-clang}
command -v "$clang" >/dev/null || die "clang not found: $clang"

mkdir -p -- "$(dirname -- "$out")"
mkdir -- "$out"
out=$(realpath "$out")
src=$out/aosp
gen=$out/generated
linkroot=$out/linkroot
prebuilt=$out/prebuilt
mkdir -p "$src/libc" "$src/libdl" "$src/binder-ndk" \
  "$src/soong/cc/ndkstubgen" "$src/soong/cc/symbolfile" \
  "$src/soong/android" "$gen" \
  "$linkroot/apex/com.android.runtime/lib64/bionic" \
  "$linkroot/system/lib64"

tag=android-15.0.0_r1
base=https://android.googlesource.com/platform
fetch_tree() {
  local url=$1 expected=$2 archive=$3 tree=$4 actual
  curl -fLsS --proto '=https' --proto-redir '=https' \
    --max-filesize 100000000 -o "$archive" "$url" || die "download failed: $url"
  python3 - "$archive" <<'PY'
import pathlib, sys, tarfile
archive = sys.argv[1]
with tarfile.open(archive, "r:gz") as tf:
    members = tf.getmembers()
    links = []
    for member in members:
        name = pathlib.PurePosixPath(member.name)
        if name.is_absolute() or ".." in name.parts:
            raise SystemExit(f"unsafe AOSP archive path: {member.name}")
        if member.issym() or member.islnk():
            target = pathlib.PurePosixPath(member.linkname)
            if target.is_absolute():
                raise SystemExit(f"unsafe absolute AOSP archive link: {member.name} -> {member.linkname}")
            links.append(member.name.rstrip("/"))
    for member in members:
        for link in links:
            if member.name.startswith(link + "/"):
                raise SystemExit(f"AOSP archive writes below a symlink: {member.name}")
PY
  tar -xzf "$archive" -C "$tree"
  actual=$(tar --format=gnu --sort=name --mtime='@0' --owner=0 --group=0 \
    --numeric-owner -cf - -C "$tree" . | sha256sum | cut -d' ' -f1)
  [[ $actual == "$expected" ]] || die "canonical source tree SHA-256 mismatch for $url: $actual"
}

# These are small source-only Gitiles archives from the Android 15 / API 35
# release tag. Their SHA-256 values pin the exact downloaded bytes.
fetch_tree "$base/bionic/+archive/$tag/libc.tar.gz" \
  bf19770fad439db419ba39517ea8d357223512c3454691601b38e8772c6b733e \
  "$src/libc.tar.gz" "$src/libc"
fetch_tree "$base/bionic/+archive/$tag/libdl.tar.gz" \
  2adf9259b82a4ef80d44ffab51b4a674366793438370f2bc7118334cefde898e \
  "$src/libdl.tar.gz" "$src/libdl"
fetch_tree "$base/frameworks/native/+archive/$tag/libs/binder/ndk.tar.gz" \
  f07392d93ca0bf48a29f0c2a6b9e62927caaf4ebca2415932f4be348af3ae30d \
  "$src/binder-ndk.tar.gz" "$src/binder-ndk"
fetch_tree "$base/build/soong/+archive/$tag/cc/ndkstubgen.tar.gz" \
  1bf9c81a4ebeba6ad6f62de0be619f1867e5ff828c129f68201acac4bbefc9d5 \
  "$src/ndkstubgen.tar.gz" "$src/soong/cc/ndkstubgen"
fetch_tree "$base/build/soong/+archive/$tag/cc/symbolfile.tar.gz" \
  6c52305277de99ebc3d3b4ae9a61ca49720821bd3a7fefa094c500a07b3644f0 \
  "$src/symbolfile.tar.gz" "$src/soong/cc/symbolfile"
api_b64=$src/api_levels.go.b64
api_go=$src/soong/android/api_levels.go
curl -fLsS --proto '=https' --proto-redir '=https' \
  --max-filesize 1000000 -o "$api_b64" \
  "$base/build/soong/+/android-15.0.0_r1/android/api_levels.go?format=TEXT" ||
  die "could not download AOSP API level source"
python3 - "$api_b64" "$api_go" <<'PY'
import base64, pathlib, sys
pathlib.Path(sys.argv[2]).write_bytes(base64.b64decode(pathlib.Path(sys.argv[1]).read_bytes()))
PY
api_sha=$(sha256sum "$api_go" | cut -d' ' -f1)
[[ $api_sha == 8a3b75291f465bf1c618cfed8b584d9c60a1da189a7b76e0f10816a7d066f376 ]] ||
  die "SHA-256 mismatch for AOSP api_levels.go: $api_sha"

# Use the release-tagged Soong API map, rather than hand-maintained API names.
python3 - "$api_go" "$src/soong/api_levels.json" <<'PY'
import json, pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text()
match = re.search(
    r"func getApiLevelsMapReleasedVersions\(\) \(map\[string\]int, error\) \{\s*"
    r"return map\[string\]int\{(.*?)\n\s*\}, nil",
    text, re.S)
if not match:
    raise SystemExit("could not parse AOSP released API level map")
levels = {name: int(value) for name, value in
          re.findall(r'"([A-Za-z0-9-]+)"\s*:\s*(\d+)', match.group(1))}
if levels.get("VanillaIceCream") != 35:
    raise SystemExit("AOSP source does not identify VanillaIceCream as API 35")
pathlib.Path(sys.argv[2]).write_text(json.dumps(levels, sort_keys=True) + "\n")
PY

stubgen=$src/soong/cc/ndkstubgen/__init__.py
export PYTHONPATH=$src/soong/cc
python3 "$stubgen" --arch arm64 --api 35 --api-map "$src/soong/api_levels.json" \
  "$src/libc/libc.map.txt" "$gen/libc.c" "$gen/libc.map" "$gen/libc-symbols.txt"
python3 "$stubgen" --arch arm64 --api 35 --api-map "$src/soong/api_levels.json" \
  "$src/libdl/libdl.map.txt" "$gen/libdl.c" "$gen/libdl.map" "$gen/libdl-symbols.txt"
python3 "$stubgen" --arch arm64 --api 35 --systemapi --api-map "$src/soong/api_levels.json" \
  "$src/binder-ndk/libbinder_ndk.map.txt" "$gen/libbinder_ndk.c" \
  "$gen/libbinder_ndk.map" "$gen/libbinder_ndk-symbols.txt"

target=aarch64-linux-android35
build_stub() {
  local soname=$1 source=$2 map=$3 output=$4
  "$clang" --target="$target" -fuse-ld=lld -fPIC -shared -nostdlib \
    -fno-unwind-tables -Wno-incompatible-library-redeclaration \
    -Wno-invalid-noreturn -Wl,--no-undefined \
    -Wl,--version-script="$map" -Wl,-soname,"$soname" \
    -o "$output" "$source"
}
build_stub libc.so "$gen/libc.c" "$gen/libc.map" \
  "$linkroot/apex/com.android.runtime/lib64/bionic/libc.so"
build_stub libdl.so "$gen/libdl.c" "$gen/libdl.map" \
  "$linkroot/apex/com.android.runtime/lib64/bionic/libdl.so"
build_stub libbinder_ndk.so "$gen/libbinder_ndk.c" "$gen/libbinder_ndk.map" \
  "$linkroot/system/lib64/libbinder_ndk.so"

# The generated shared libraries above are link-time stubs only. They are not
# copied to prebuilt/; the GNSS outputs link to the real Android library SONAMEs
# and use symbols listed by AOSP for API 35.
make -C "$repo/packages/omamobile-gnss/bionic" \
  CLANG="$clang" BIONIC="$src/libc" BINDER="$src/binder-ndk" \
  CHROOT="$linkroot" OUT="$prebuilt"

{
  printf 'recipe=build-gnss-bionic-open-source.sh\n'
  printf 'omamobile_source_commit=%s\n' "$source_commit"
  printf 'aosp_tag=%s\n' "$tag"
  printf 'aosp_api=35\n'
  printf 'aosp_bionic_commit=361ba86734fb2821a6adcfdf775db8abd04e0de0\n'
  printf 'aosp_frameworks_native_commit=f7274fca5e36082674740bc6c976f73c4578d009\n'
  printf 'aosp_build_soong_commit=3fe78dc9b32f1ac3f7eb279ae9376d7037b18452\n'
  printf 'clang=%s\n' "$($clang --version | head -1)"
  printf 'source_tree_sha256:\n'
  printf '%s  libc\n' bf19770fad439db419ba39517ea8d357223512c3454691601b38e8772c6b733e
  printf '%s  libdl\n' 2adf9259b82a4ef80d44ffab51b4a674366793438370f2bc7118334cefde898e
  printf '%s  binder-ndk\n' f07392d93ca0bf48a29f0c2a6b9e62927caaf4ebca2415932f4be348af3ae30d
  printf '%s  ndkstubgen\n' 1bf9c81a4ebeba6ad6f62de0be619f1867e5ff828c129f68201acac4bbefc9d5
  printf '%s  symbolfile\n' 6c52305277de99ebc3d3b4ae9a61ca49720821bd3a7fefa094c500a07b3644f0
  printf 'api_levels_sha256=%s\n' "$api_sha"
  printf 'download_archive_sha256 (canonical extracted tree hashes above are pinned):\n'
  sha256sum "$src"/*.tar.gz "$api_go"
  printf 'outputs_sha256:\n'
  find "$prebuilt" -type f -print0 | sort -z | xargs -0 sha256sum
} > "$out/manifest.txt"

printf 'Built GNSS Bionic outputs in %s\n' "$prebuilt"
printf 'AOSP link-time stubs and input hashes: %s\n' "$out/manifest.txt"
