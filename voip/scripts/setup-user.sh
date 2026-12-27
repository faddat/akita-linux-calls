#!/bin/sh
set -eu

here=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
dest=${XDG_CONFIG_HOME:-"$HOME/.config"}/baresip-8a
mkdir -p "$dest"
cp "$here/config/config" "$dest/config"
cp "$here/config/accounts" "$dest/accounts"
chmod 700 "$dest"
chmod 600 "$dest/accounts"
chmod 644 "$dest/config"
printf 'Created %s\nAdd your SIP provider or PBX account to %s/accounts, then run:\n  baresip -f %s\n' "$dest" "$dest" "$dest"
