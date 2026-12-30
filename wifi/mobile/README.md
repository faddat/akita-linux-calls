# Owner-controlled Wi-Fi for the Akita RAM desktop

This is an experimental guest helper for the Pixel 8a apps image. The
[hardware trial](../../docs/AKITA-HARDWARE.md) reached a software-blocked
Broadcom station. Only synthetic fixtures have exercised this helper.
A real association, DHCP, DNS and Chat over Wi-Fi remain unverified.

## Before enabling

Use the Akita display kernel `7.3.0-rc6-akita-lab2-03014b76-display330-tmu`
and the [apps build](../../native/apps/). Include the owner's four Akita Wi-Fi
files and the [signed database](../REGDB.md) with the normal
[RAM packaging](../../native/README.md). With `AKITA_DESKTOP=apps` and all
three private inputs, the staging script installs this directory's
`akita_wifi.py` as `/usr/local/bin/akita-mobile-wifi` with root ownership
and mode 0755. It has no boot hook.

Claim the [Phosh seat](../../native/SEAT.md) with a temporary PIN, unlock
it on the handset, and keep a pinned USB NCM root session open. The helper
checks the seat marker, account status and active session. It cannot prove
that the person at the screen just unlocked it.

In **that root session** run the read-only preflight.

```sh
/usr/local/bin/akita-mobile-wifi --check
```

The default action checks eligibility too. It rejects other boards, virtual
guests, nonvolatile roots, storage or modem support, missing or changed
staged files, a missing SSH link, existing default routes, saved profiles,
active managers and unexpected radios. It neither starts services nor
invokes nmcli. A fresh radio stack and the known blocked station are the
two accepted starting states.

## Opt in and join

**Enabling allows wireless transmission and normal Wi-Fi discovery.**
Use a trusted lab network. To allow this session, run the following command
once in the held USB session.

```sh
/usr/local/bin/akita-mobile-wifi --enable
```

Wait for `AKITA_WIFI_ENABLED`. Open **Settings → Wi-Fi** on the handset,
choose your network and enter its credentials there. Select a temporary
or user-only connection if offered. Never send a password or network name
to this helper. It accepts no credentials, never enumerates access points
and starts without saved profiles. NetworkManager can reconnect to a
network selected during this session until you stop it.

Run `/usr/local/bin/akita-mobile-wifi --status` for a coarse, read-only
check. `AKITA_WIFI_CONNECTED` means NetworkManager reports the station
activated. It does not check an external site, DNS resolution, Chat
delivery or Internet access.

A join can install a Wi-Fi default route and DNS. The existing host
guards intentionally reject a phone with a default route. **Keep the
existing USB session open for teardown.** No guard or SSH setting changes.
Ending an SSH shell alone does not stop the system services.

## Stop

From the held USB session, or an existing local root shell on the same
Akita RAM system, run the following command.

```sh
/usr/local/bin/akita-mobile-wifi --stop
```

Expect `AKITA_WIFI_STOPPED`. On an error, check the USB connection and
retry teardown from an existing administrative session. Treat an
unconfirmed stop as potentially active. Do not loosen SSH or board
checks to reconnect. This helper does not reboot the phone.

## Scope and safeguards

- The original service masks and module blacklists stay in place. Explicit
  loading uses a software-blocked rfkill default. The helper requires
  PCI `14e4:4449` on the Akita host, `brcmfmac`, WCC, `wlp1s0` and a unique
  matching rfkill device. It never toggles a whole radio class.
- Only the dedicated units under `/run/systemd/system` start the stock
  supplicant and NetworkManager. A single-use marker gates the unblock
  action. The profile uses NetworkManager 1.46.0-2 and wpa_supplicant
  2:2.10-8. A package change requires review.
- The strict keyfile exclusion leaves only the exact Wi-Fi interface
  eligible, including on configuration reload. USB stays unmanaged at
  `169.254.42.1/16`. The script checks USB carrier, address, manager state,
  DNS and default routes at startup and on status requests. It never
  configures the USB link. Connectivity probes, automatic wired profiles,
  WWAN and Bluetooth plugins are disabled or hidden.
- NetworkManager's profile directories and runtime state use private
  tmpfs mounts. The manager cannot import host profiles. Its saved profiles
  disappear when its process exits. Desktop agents may keep their own
  secrets in the volatile user session. This helper does not inspect,
  erase or promise to clear a user's keyring.
- The manager can write Wi-Fi DNS to the initially empty volatile
  `/etc/resolv.conf`. Cleanup only clears a NetworkManager-generated file.
  The service's stop hook and manual fallback reblock the identified
  WLAN, take it down and flush its addresses and routes. The loaded kernel
  modules remain available in RAM. USB remains the administrative link.
  These checks cannot recover a hardware hang or guarantee radio silence.

## Offline tests

```sh
python3 -B -m unittest discover -s wifi -p 'test_mobile*.py' -v
```

These tests use temporary synthetic device trees, network states, service
responses and firmware markers. They block external commands. No packages,
radio, network, system service or guest are required.
