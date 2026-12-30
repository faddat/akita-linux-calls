#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  cat <<'EOF'
Usage: sudo ./rebuild-manjaro-arm-rootfs.sh NEWDIR [options]

Options:
  --stage base|ui|all|apps  Provisioning stage (default: base)
  --mirror NAME             atlas|mirrorservice|chemnitz|infania
  --archive FILE            Reuse an existing official archive, still checksum it
  --cache-dir DIR           Reuse a pacman package cache read-only

The destination must not already exist. No device is flashed or deployed.
EOF
}

die() { echo "Error: $*" >&2; exit 1; }

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  die "run this entrypoint as root in the aarch64 Linux guest"
fi

[[ $(uname -m) == aarch64 ]] || die "this entrypoint requires an aarch64 Linux guest"
command -v curl >/dev/null || die "curl is required"
command -v sha256sum >/dev/null || die "sha256sum is required"
command -v tar >/dev/null || die "tar is required"
command -v unshare >/dev/null || die "unshare is required"
command -v mount >/dev/null || die "mount is required"
command -v findmnt >/dev/null || die "findmnt is required"
command -v mountpoint >/dev/null || die "mountpoint is required"
command -v realpath >/dev/null || die "realpath is required"
command -v chroot >/dev/null || die "chroot is required"

[[ $# -ge 1 ]] || { usage >&2; exit 2; }
newdir=$1
shift
stage=base
mirror=mirrorservice
archive_arg=
cache_arg=
while [[ $# -gt 0 ]]; do
  case "$1" in
    --stage) [[ $# -ge 2 ]] || die "--stage needs a value"; stage=$2; shift 2 ;;
    --mirror) [[ $# -ge 2 ]] || die "--mirror needs a value"; mirror=$2; shift 2 ;;
    --archive) [[ $# -ge 2 ]] || die "--archive needs a file"; archive_arg=$2; shift 2 ;;
    --cache-dir) [[ $# -ge 2 ]] || die "--cache-dir needs a directory"; cache_arg=$2; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "unknown argument: $1" ;;
  esac
done

case "$stage" in base|ui|all|apps) ;; *) die "stage must be base, ui, all, or apps" ;; esac
case "$mirror" in
  atlas) mirror_url=https://mirrors.atlas.net.co/manjaro/arm-stable ;;
  mirrorservice) mirror_url=https://www.mirrorservice.org/sites/repo.manjaro.org/repos/arm-stable ;;
  chemnitz) mirror_url=https://ftp.tu-chemnitz.de/pub/linux/manjaro/arm-stable ;;
  infania) mirror_url=https://ftpmirror1.infania.net/mirror/manjaro/arm-stable ;;
  *) die "mirror must be atlas, mirrorservice, chemnitz, or infania" ;;
esac

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
provision_script=$script_dir/provision-manjaro-arm.sh
checksum_file=$script_dir/SHA256SUMS
archive_name=Manjaro-ARM-aarch64-20261102.tar.gz
archive_url=https://github.com/manjaro-arm/rootfs/releases/download/20261102/Manjaro-ARM-aarch64-latest.tar.gz
[[ -f $provision_script ]] || die "missing $provision_script"
[[ -f $checksum_file ]] || die "missing $checksum_file"

[[ $newdir == /* ]] || die "NEWDIR must be an absolute path"
newdir=$(realpath -m -- "$newdir")
[[ $newdir != / ]] || die "refusing / as NEWDIR"
[[ -d $(dirname -- "$newdir") ]] || die "NEWDIR parent must already exist"
if [[ -e $newdir || -L $newdir ]]; then
  die "NEWDIR already exists: $newdir"
fi
manifest_path=${newdir}.manifest.txt
package_manifest=${newdir}.packages.txt
repo_snapshot_path=${newdir}.repo-snapshot.txt
if [[ -e $manifest_path || -e $package_manifest || -e $repo_snapshot_path ]]; then
  die "private output manifest already exists beside NEWDIR"
fi

if [[ -n $archive_arg ]]; then
  archive_path=$(realpath -e -- "$archive_arg")
  [[ -f $archive_path ]] || die "archive is not a regular file"
  remove_temp_dir=
else
  temp_dir=$(mktemp -d)
  archive_path=$temp_dir/$archive_name
  remove_temp_dir=$temp_dir
  trap '[[ -z ${remove_temp_dir:-} ]] || rm -rf -- "$remove_temp_dir"' EXIT
  curl --fail --location --retry 3 --connect-timeout 20 --output "$archive_path" "$archive_url"
fi

expected=$(awk -v n="$archive_name" '$2 == n { print $1 }' "$checksum_file")
[[ $expected =~ ^[0-9a-f]{64}$ ]] || die "missing or malformed pinned archive digest"
actual=$(sha256sum -- "$archive_path" | awk '{print $1}')
[[ $actual == "$expected" ]] || die "archive SHA-256 mismatch; no extraction performed"
echo "Verified official Manjaro ARM rootfs archive SHA-256: $actual"

if [[ -n $cache_arg ]]; then
  cache_dir=$(realpath -e -- "$cache_arg")
  [[ -d $cache_dir ]] || die "cache path is not a directory"
else
  cache_dir=
fi

umask 022
mkdir -m 0755 -- "$newdir"
tar --numeric-owner --same-owner --same-permissions --xattrs --acls --selinux \
  -xzf "$archive_path" -C "$newdir"
[[ -f $newdir/etc/pacman.conf ]] || die "archive did not contain /etc/pacman.conf"
if ! grep -Eq '^[[:space:]]*SigLevel[[:space:]]*=[[:space:]]*Required([[:space:]]|$)' "$newdir/etc/pacman.conf"; then
  die "rootfs pacman.conf does not require package signatures"
fi
printf '## Selected official Manjaro ARM stable mirror: %s\nServer = %s/$repo/$arch\n' \
  "$mirror" "$mirror_url" > "$newdir/etc/pacman.d/mirrorlist"

unshare --mount --propagation private /bin/bash -s -- \
  "$newdir" "$stage" "$cache_dir" "$provision_script" <<'INNER'
set -Eeuo pipefail
root=$1
stage=$2
cache_dir=$3
provision_script=$4
cache_mount=$root/var/cache/pacman/rebuild-cache
mtab_backup=$root/etc/.mtab-rebuild-backup
conf_backup=$root/etc/.pacman.conf-rebuild-backup
inner_script=$root/tmp/provision-manjaro-arm.sh
proc_mounted=0
dev_mounted=0
sys_mounted=0
cache_mounted=0

cleanup() {
  status=$?
  trap - EXIT INT TERM HUP
  set +e
  [[ $cache_mounted == 0 ]] || umount -R "$cache_mount" || true
  [[ $sys_mounted == 0 ]] || umount -R "$root/sys" || true
  [[ $dev_mounted == 0 ]] || umount -R "$root/dev" || true
  [[ $proc_mounted == 0 ]] || umount "$root/proc" || true
  rm -f -- "$inner_script"
  if [[ -e $mtab_backup || -L $mtab_backup ]]; then
    rm -f -- "$root/etc/mtab"
    mv -- "$mtab_backup" "$root/etc/mtab"
  fi
  if [[ -e $conf_backup ]]; then
    mv -- "$conf_backup" "$root/etc/pacman.conf"
  fi
  for path in "$root/proc" "$root/dev" "$root/sys" "$cache_mount"; do
    if mountpoint -q -- "$path"; then
      echo "Mount will be released when the private namespace exits: $path" >&2
    fi
  done
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP

mount --make-rprivate /
mkdir -p "$root/proc" "$root/dev" "$root/sys" "$root/tmp" "$cache_mount"
mount -t proc proc "$root/proc"
proc_mounted=1
mount --rbind /dev "$root/dev"
mount --make-rslave "$root/dev"
dev_mounted=1
mount --rbind /sys "$root/sys"
mount --make-rslave "$root/sys"
sys_mounted=1

# Pacman uses mtab for CheckSpace. The chroot root is a directory on the
# guest filesystem, so provide its accurate backing filesystem as its `/`.
if [[ -e $root/etc/mtab || -L $root/etc/mtab ]]; then
  cp -a -- "$root/etc/mtab" "$mtab_backup"
fi
rm -f -- "$root/etc/mtab"
read -r fs_source fs_type fs_options < <(findmnt -n -T "$root" -o SOURCE,FSTYPE,OPTIONS)
printf '%s / %s %s 0 0\n' "$fs_source" "$fs_type" "$fs_options" > "$root/etc/mtab"

if [[ -n $cache_dir ]]; then
  mount --bind "$cache_dir" "$cache_mount"
  mount -o remount,bind,ro "$cache_mount"
  cache_mounted=1
  cache_options=$(findmnt -n -M "$cache_mount" -o OPTIONS)
  [[ ",$cache_options," == *,ro,* ]] || { echo "Package cache mount is not read-only." >&2; exit 1; }
  cp -a -- "$root/etc/pacman.conf" "$conf_backup"
  awk '
    /^\[core\][[:space:]]*$/ && !inserted {
      print "# Temporary read-only package cache used by rebuild entrypoint."
      print "CacheDir = /var/cache/pacman/pkg /var/cache/pacman/rebuild-cache"
      inserted = 1
    }
    { print }
    END { if (!inserted) exit 1 }
  ' "$root/etc/pacman.conf" > "$root/etc/pacman.conf.rebuild-tmp"
  mv -- "$root/etc/pacman.conf.rebuild-tmp" "$root/etc/pacman.conf"
  echo "Pacman cache mount options: $cache_options"
  echo "Using pacman cache read-only: $cache_dir"
fi

install -m 0755 -- "$provision_script" "$inner_script"
chroot "$root" /usr/bin/bash /tmp/provision-manjaro-arm.sh "$stage" --yes
echo "Provisioning finished in $root; no deployment was performed."
INNER

for mount_path in "$newdir/proc" "$newdir/dev" "$newdir/sys" "$newdir/var/cache/pacman/rebuild-cache"; do
  if mountpoint -q -- "$mount_path"; then
    die "mount leaked after private namespace teardown: $mount_path"
  fi
done

if [[ -n $remove_temp_dir ]]; then
  rm -rf -- "$remove_temp_dir"
  remove_temp_dir=
fi

chroot "$newdir" /usr/bin/pacman -Q > "$package_manifest"
chroot "$newdir" /usr/bin/pacman -Si pacman glibc binutils gzip iputils make fakeroot zstd \
  linux-firmware networkmanager baresip phosh > "$repo_snapshot_path"
core_db_date=$(curl -fsSI --max-time 20 "$mirror_url/core/aarch64/core.db" \
  | awk 'tolower($1) == "last-modified:" { $1=""; sub(/^[[:space:]]+/, ""); sub(/\r$/, ""); print; exit }' || true)
extra_db_date=$(curl -fsSI --max-time 20 "$mirror_url/extra/aarch64/extra.db" \
  | awk 'tolower($1) == "last-modified:" { $1=""; sub(/^[[:space:]]+/, ""); sub(/\r$/, ""); print; exit }' || true)
branch_state_date=$(curl -fsSL --max-time 20 "$mirror_url/state" \
  | awk -F= '$1 == "date" { print $2; exit }' || true)
core_db_sig_status=$(curl -sS -o /dev/null -w '%{http_code}' -I --max-time 20 "$mirror_url/core/aarch64/core.db.sig" || echo unavailable)
extra_db_sig_status=$(curl -sS -o /dev/null -w '%{http_code}' -I --max-time 20 "$mirror_url/extra/aarch64/extra.db.sig" || echo unavailable)
effective_siglevel=$(chroot "$newdir" /usr/bin/pacman-conf SigLevel | tr '\n' ' ')
root_size_kib=$(du -sk -- "$newdir" | awk '{print $1}')
package_count=$(wc -l < "$package_manifest" | tr -d '[:space:]')
if [[ -n $archive_arg ]]; then
  archive_source="verified-local-file:$archive_arg"
else
  archive_source=official-github-fetch
fi
if [[ -n $cache_dir ]]; then
  cache_source="read-only:$cache_dir"
else
  cache_source=not-used
fi
{
  printf 'source_release=manjaro-arm/rootfs:20261102\n'
  printf 'archive_url=%s\n' "$archive_url"
  printf 'archive_source=%s\n' "$archive_source"
  printf 'archive_sha256=%s\n' "$actual"
  printf 'build_time_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  printf 'stage=%s\n' "$stage"
  printf 'mirror_name=%s\n' "$mirror"
  printf 'mirror_url=%s\n' "$mirror_url"
  printf 'branch_state_date=%s\n' "${branch_state_date:-unavailable}"
  printf 'core_db_last_modified=%s\n' "${core_db_date:-unavailable}"
  printf 'extra_db_last_modified=%s\n' "${extra_db_date:-unavailable}"
  printf 'core_db_sig_http=%s\n' "$core_db_sig_status"
  printf 'extra_db_sig_http=%s\n' "$extra_db_sig_status"
  printf 'effective_pacman_siglevel=%s\n' "$effective_siglevel"
  printf 'package_cache=%s\n' "$cache_source"
  printf 'installed_package_count=%s\n' "$package_count"
  printf 'root_size_kib=%s\n' "$root_size_kib"
  printf 'package_manifest=%s\n' "$package_manifest"
  printf 'repo_package_snapshot=%s\n' "$repo_snapshot_path"
} > "$manifest_path"
echo "Private build manifest: $manifest_path"
echo "Installed package manifest: $package_manifest"
echo "Official repository package metadata: $repo_snapshot_path"
echo "Rebuilt Manjaro ARM rootfs at $newdir"
