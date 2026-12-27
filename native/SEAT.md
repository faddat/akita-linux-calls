# Phosh lock screen and local dialer

A fresh RAM boot can start with a PIN screen. The account, PIN and desktop
preferences last only until the guest shuts down. Choose a new temporary
PIN. Never reuse a device PIN. The local desktop password is separate from
the SSH key used to administer this lab. Anyone who holds that key has
administrative access, even while the graphical screen is locked.

<p>
  <img src="../docs/screens/seat-lock.png" width="23%" alt="Phosh lock screen with swipe-up arrow">
  <img src="../docs/screens/seat-keypad.png" width="23%" alt="Phosh passcode prompt before typing">
  <img src="../docs/screens/seat-home.png" width="23%" alt="Home screen with a handset shortcut">
  <img src="../docs/screens/seat-calls.png" width="23%" alt="Akita Calls open on the local line">
</p>

## Try it in the lab

Build the [two-guest lab](README.md) at this revision. Start fresh in a
terminal on the QEMU host. Omit `--mobile`, which selects the automated
virtual call test.

```sh
python3 native/lab.py /absolute/private/lab --windows --portrait
```

Wait for **Ready** in the launcher. Open a second terminal from the same
checkout and run the following command for the first guest.

```sh
python3 native/seat.py /absolute/private/lab one
```

Type a new 8 to 12 digit PIN twice at the private prompt. Confirm the lock
screen appears. Swipe up by dragging from the bottom toward the top, enter
the PIN on screen and select **Unlock**. Tap the handset at top left to
open the dialer. Use `two` for a second independent session. Close both
machines with Control-C in the launcher. If you forget a PIN, close the
guests and start fresh.

On the display-kernel test, both guests booted from RAM. We verified the
passcode screen, accepted a temporary PIN via the virtual touchscreen,
opened the favorite and observed the SIP listener at `127.0.0.1:5060`.
This mode provides no test SIP peer or virtual audio setup. Use the
[private keypad lab](PBX-BUILD.md) instead for calls between the two guests.

## Board implementation and limits

The optional `--start-seat IFACE` operation in [board.py](board.py)
is for a separately booted, operator-controlled Akita RAM lab with its
working USB NCM connection. It cannot start a phone kernel or install
Linux. It first runs the normal post-boot report, prompts for a temporary
PIN, rechecks the link and uses the pinned SSH connection. The PIN travels
on standard input. There is no PIN argument, log or host-side PIN file.

The guest requires a 1080×2400 DSI connector on Akita or the virtual
portrait connector in QEMU. It rejects unexpected block devices, active
default routes, persistent roots and existing sessions. On success it
sets the handset password in the volatile overlay, starts the packaged
Phosh service and adds Akita Calls as a favorite. The normal screen lock
and idle timeout stay enabled. There is no automatic call, default audio
route change, Wi-Fi association or modem startup. Check the lock screen
visually. On this Phosh build, the logind lock hint did not reliably reflect
the initial passcode screen.

The [physical 8a](../docs/AKITA-HARDWARE.md) ran the in-guest seat command
with a temporary lock and a separate private prompt for the operator PIN.
The virtual screenshots above illustrate the UI. The physical test does
not establish suspend, acoustic audio, cellular or emergency service.
