# Run the two-extension keypad lab

This optional mode starts a Kamailio server on the first Manjaro guest.
Both guests register with fresh, temporary accounts. The dialers show the
full keypad with the opposite extension already entered. Guest 1001 can
call 1002 and guest 1002 can call 1001. There is no trunk, public number,
provider account or route to an emergency service. SIP and RTP in this
test are unencrypted. Keep the virtual network isolated.

## Prepare a private runtime

Use a disposable ARM64 Debian 13 builder with the trusted Debian package
indexes, `libsqlite3-0` and `libc6`. Run as an ordinary user from the repository
root. The packager executes the selected binary and loader, so the extracted
input and the builder's libraries must be trusted.

```sh
set -eu
umask 077
repo=$(pwd -P)
work=$(mktemp -d)
mkdir "$work/extracted"
(
  cd "$work"
  apt-get download kamailio kamailio-sqlite-modules
  for deb in ./*.deb; do dpkg-deb -x "$deb" extracted; done
)
"$repo/native/pack-pbx.sh" "$work/extracted" "$work/kit"
(cd "$work/kit" && sha256sum -c SHA256SUMS)
printf 'Private kit directory %s\n' "$work/kit"
```

The test used Debian packages `6.0.1-1+deb13u2`. The script checks the
reported upstream version (6.0.1) and the library dependencies of the
executable and all 13 selected modules. It includes the AArch64 loader,
libc, libm and libsqlite3. The resulting kit measured 13 MiB, with 18
runtime files and a sorted checksum manifest. It contains no account
database. A fresh absolute output path under a canonical directory you own
with mode 0700 is required. The script refuses to overwrite an existing kit.

Copy only the kit directory to the QEMU host over a trusted, private link.
Preserve owner-only modes. The manifest detects transfer mistakes. It
does not authenticate the source of executable code.

## Make the call

Use the [two-guest lab](README.md) built from this revision, with Python
3.11 or later and SQLite serialization support on the **host**. Start a
fresh pair with the private kit in a directory separate from the VM images.

```sh
lab=/absolute/private/lab
kit=/absolute/private/kit
python3 native/lab.py "$lab" --mobile --windows --low-data --pbx "$kit"
```

Wait for **SIP registered** on both handsets. Press **Call extension**,
then **Answer** and **End call** on the other handset. Try a return call.
Use `--portrait` in place of `--windows` for a headless test, or omit
`--low-data` to use G.711. The same [speech, decline, mute and echo
tests](README.md#verify-two-way-speech-and-call-controls) work in this mode.
Control-C in the launcher closes both guests. A new session needs new
accounts, so restart the pair after a dialer or server crash.

The launcher checks both guest identities, the private Ethernet addresses,
the absence of default routes and the RAM-backed runtime. It creates two
fresh passwords and the SQLite database in memory, then sends them over
the existing pinned SSH connections. Kamailio runs as an unprivileged
user on `10.77.0.3:5060`. Each guest consumes a mode-0400 account file
once. The temporary Baresip profile and the database live in volatile
guest storage. Passwords stay out of command arguments and launcher logs.

## Test scope

A fresh two-guest run with Opus passed the forward and return calls,
decline, mute and unmute, and synthetic echo. The four one-way speech
scores were 0.972–0.973 STOI. During mute, the receiving side's RMS fell
from 4166 to 0.08 sample units while the reverse stream remained above
4100. Both one-use account files were gone after startup. These are
software tests on a virtual LAN. Physical audio, cellular data and carrier
calling remain untested.
