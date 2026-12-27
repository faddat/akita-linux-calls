# Offline wireless regulatory database for the Pixel 8a RAM build

The optional `wifi/stage_regdb.py` validates the signed database that Linux
cfg80211 requests as `regulatory.db` and `regulatory.db.p7s`. These are separate
from the four BCM4383 firmware files. The script runs on the build host. It
never contacts a mirror or phone, installs packages, loads modules, chooses
a country or changes any radio setting.

The reference pair came from the **upstream** files in Debian
`trixie/main` package `wireless-regdb` version `2026.09.03-1~deb13u1`, obtained
through APT with authenticated repository metadata. The package also has a
Debian signing variant. Use the two explicit `-upstream` names below to match
the kernel's built-in signer. No database, signature, certificate or package
is bundled here.

| Input | SHA-256 |
| --- | --- |
| regulatory.db | `7e236caecd939c8ec98be4870bf30422f28ffef2565a38aaaa2d9ddabd0c2641` |
| regulatory.db.p7s | `50332f0db09b8bcc719235ec4985c27377f2cc2f42abb7b5dcf951866c5a888a` |
| wens certificate in DER format | `eeb049594eb3a83e50bfb6782e7fdf9e96fbd5c2954a0bbb0931cd55321d0bcf` |

## Prepare inputs from existing local files

Use an offline Linux build host with Python 3.10+, OpenSSL 3 or newer, and
`dpkg-deb` if extracting the package. Start in the project root. Set `DEB`
to the path of the authenticated local package. Set `KERNEL` to the root of
the local linux-omamobile tree at
`03014b76eb5179e5058bca601d03c3125556d1b6`. The metadata checks below identify
the package. Authentication comes from the earlier APT retrieval.

Use a fresh private temporary directory and copy only the upstream pair
under the names expected by Linux.

```sh
set -eu
umask 077
work=$(mktemp -d)
test "$(dpkg-deb -f "$DEB" Package)" = wireless-regdb
test "$(dpkg-deb -f "$DEB" Version)" = '2026.09.03-1~deb13u1'
dpkg-deb -x "$DEB" "$work/package"
fw="$work/package/usr/lib/firmware"
mkdir "$work/input"
cp "$fw/regulatory.db-upstream" "$work/input/regulatory.db"
cp "$fw/regulatory.db.p7s-upstream" "$work/input/regulatory.db.p7s"
```

Read the kernel's [wens certificate](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/net/wireless/certs/wens.hex)
from the local tree. Check the DER bytes before creating a PEM file.

```sh
python3 -I - "$KERNEL/net/wireless/certs/wens.hex" "$work/wens.pem" <<'PY'
import hashlib
from pathlib import Path
import re
import ssl
import sys

text = Path(sys.argv[1]).read_text(encoding="ascii")
der = bytes(int(h, 16) for h in re.findall(r"0x([0-9a-fA-F]{2})", text))
expected = "eeb049594eb3a83e50bfb6782e7fdf9e96fbd5c2954a0bbb0931cd55321d0bcf"
if hashlib.sha256(der).hexdigest() != expected:
    raise SystemExit("Unexpected wens certificate")
with Path(sys.argv[2]).open("x", encoding="ascii") as pem:
    pem.write(ssl.DER_cert_to_PEM_cert(der))
PY
```

## Verify and stage

With a previously extracted pair and a local `wens.pem`, start here and
substitute those paths. The third argument must be a **new directory**
under an existing private parent. Input files must be regular files.

```sh
python3 -I wifi/stage_regdb.py "$work/input" "$work/wens.pem" "$work/verified"
(cd "$work/verified" && sha256sum -c MANIFEST.sha256)
```

The script checks the two pinned hashes and the DER fingerprint. It rebuilds
one canonical PEM from the verified DER, ignores embedded CMS certificates
for signer selection, and gives OpenSSL only the pinned signer as the trust
anchor. It checks the detached binary signature and compares the verified
content with the original input bytes. A mismatched signer, malformed input,
missing verifier or failed signature stops the operation. Existing output
paths are never reused.

The resulting directory has mode 0700. Its three files have mode 0600.
Use `--regdb` in the [Akita builder](../native/README.md#private-board-inputs)
to include just `regulatory.db` and `regulatory.db.p7s` beneath
`/usr/lib/firmware/updates/` in the fresh Manjaro image. Keep the manifest on the
build host. Preserve `CONFIG_CFG80211_REQUIRE_SIGNED_REGDB=y` and
`CONFIG_CFG80211_USE_KERNEL_REGDB_KEYS=y`. Linux still checks the signature
itself. This step does not establish a wireless connection or authorize
transmission on any particular channel.

## Offline tests

```sh
python3 -B -m unittest discover -s wifi -p test_stage_regdb.py -v
```

The tests generate temporary signers and detached signatures. They include
a different key with the same issuer and serial, modified content, changed
file hashes, symlink rejection, and cleanup after verification failure.
When updating the package, review both file digests and the kernel signer
together. The tool has no command-line override for the pins.
