# Iroh Check for a running Pixel 8a

This optional Phosh favorite lets a tester call a paired Mac over USB with
two synthetic voices. Use this to check the link, frame counters, mute and
hangup without accessing a microphone or playing sound. The Mac answers
the one paired test endpoint automatically. Each exchange lasts at most
60 seconds. No carrier or emergency service is available.

<p>
  <img src="../../docs/screens/check-start.png" width="27%" alt="Iroh Check favorite in Phosh">
  <img src="../../docs/screens/check-connected.png" width="27%" alt="Connected test with frame counters">
  <img src="../../docs/screens/check-muted.png" width="27%" alt="Synthetic speech muted">
</p>

These screens come from the isolated virtual lab. The hardware results
cover the [separate USB backend measurements](../../docs/AKITA-HARDWARE.md).

## Run

Start only on a verified [Akita Manjaro RAM desktop](../../native/SEAT.md)
with the [voice helper](../ROOT.md) included, screen lock enabled,
and a single direct USB link with no default route. Leave Android alone
if it is running. This command cannot start Linux or switch partitions.

Follow the [Mac setup and synthetic sample generation](../probe/) steps.
Use a trusted checkout and helper, your own private board bundle matching
that boot, the verified Mac USB interface and freshly generated fixtures.

```sh
python3 -I -B iroh/touch/mac.py /private/board \
    --interface en17 --helper /private/build/akita-iroh \
    --samples "$work/synthetic" --minutes 15
```

Wait for the ready message, then tap **Iroh Check** on the phone and
**Call Mac**. Watch both frame counts. Mute the synthetic voice and end
the call. Close Iroh Check before pairing again. Stop the responder
with Control-C or let the time limit expire. Rebooting ends the volatile
session and loses its settings.

The Mac checks the pinned SSH service and verifies the running root,
kernel, seat and route. [install.py](install.py) accepts a fixed set of
files in the RAM overlay. Pairing generates a new identity on each device.
Only the public IDs are exchanged. The phone checks its link again when
launching. The Mac rechecks the link during the test. Keep control pipes,
pairing data and generated audio private.
