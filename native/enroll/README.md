# Akita touchscreen PIN setup

The default build is a **discard-only demo**. Use invented digits only.
A separate Linux client can request a temporary screen PIN for one Akita
RAM boot. It requires a trusted local supervisor and an isolated Phoc
session. Neither program can set a password, launch Phosh or unlock a
screen by itself. Neither has a command-line mode switch.

## Check it without a phone

From the repository root, use a C11 compiler and make. The layout preview
also needs pkg-config, Pango and Cairo. It draws three synthetic screens,
including a mismatch and a fixed number of dots. It never opens a display.

```sh
make -C native/enroll check preview check-client client-preview
python3 -B -m unittest discover -s native/tests -p 'test_enroll*.py' -v
```

Inspect `preview.png` and `client-preview.png` in `native/enroll/build/`.
The demo fixture generates fake values in memory and exercises lengths,
deletion, reset, mismatch, cancellation, buffer clearing, a failed write,
an incomplete frame, trailing bytes, a retained writer and an unsuccessful
child. The client fixture exercises cancellation at each screen, mismatch,
single-packet submission and refusal of invalid supervisor descriptors.
On Linux it verifies kernel-provided credentials on a local sequenced
packet. On macOS it uses a datagram pair only to check packet boundaries.
The Python tests build both programs when GTK3 headers are present.

## Standalone demo

On a Linux builder with GTK3 and PangoCairo development files, run
`make -C native/enroll`. The resulting `build/akita-enroll-demo` accepts no
arguments. It requires an existing, trusted Wayland session running as the
same unprivileged user, a private mode-0700 `XDG_RUNTIME_DIR` and a local
`WAYLAND_DISPLAY` named `wayland-N`. It does not start Phoc, take a seat,
open input devices directly or depend on Python bindings. The design targets
a portrait 1080×2400 panel at 3× scale. A surface below 320×660 logical
pixels cannot accept entry.

- The welcome page offers **Try the keypad** or **Cancel**. There is no
  default or automatically submitted value.
- Tap 8–12 digits, then **Continue**. Repeat the entry and tap **Confirm and
  discard**. A mismatch clears both attempts and returns to the first step.
  **Delete** removes one digit. **Start over** clears both attempts.
- A touch must begin and end on the same button. Dragging off a button
  cancels that press. The keypad ignores emulated pointer clicks and
  keyboard input. Only the number of filled dots changes.
- Cancel, close, focus loss or 60 seconds of inactivity clears the entry.
  The parent also bounds the child's lifetime to about three minutes.
  Exit status 0 means one practice frame was accepted and discarded, 2 means
  cancellation, and 1 means failure. No status represents a working lock.

## Demo process boundary

[demo.c](demo.c) refuses root or mismatched real and effective IDs, disables
core dumps, sets no-new-privileges and drops inherited application settings
before initializing the toolkit. It sends standard streams to the null
device. [session.c](session.c) creates an anonymous pipe before forking.
Both ends run unprivileged. The GTK child has only the write end and the
receiver only the read end. The pipe descriptors close on exec.

[entry.c](entry.c) uses fixed-size buffers. It sends a single frame of 8–12
ASCII digits followed by one newline only after matching confirmation.
The receiver waits for clean child exit, independently checks the frame and
EOF, and erases its local buffer. It rejects a still-open writer, extra
bytes, malformed input or a failed child. The renderer sees only the phase,
length and mismatch flag. It draws the controls itself, with no editable
widget, clipboard or accessibility text value. The accessibility bridge is
disabled inside both programs. Screen reader access remains an open issue.

**The prototype cannot establish who supplied the input.**
The compositor receives touches. A hostile compositor, root operator,
injected library or compromised client can learn or substitute an entry.
Masking still reveals length. Explicit erasure cannot guarantee that all
registers, kernel buffers or memory copies are erased. The two processes
share a UID. No authentication decision should trust the child's claim
that someone confirmed a PIN.

## Optional first-boot client

Build separately on Linux with `make -C native/enroll client`. Only the
trusted supervisor should launch `build/akita-enroll-client`. It takes no
arguments. The build shares the hardened GTK startup, touch handling,
masked drawing and fixed-size entry buffers with the demo. The demo
receiver and fork code are excluded from the client.

The welcome screen offers **Choose a PIN** or **Cancel**. The PIN is for
the Linux lock screen until restart. The user enters 8–12 digits twice
and taps **Set temporary PIN**. Mismatch clears both attempts. Cancel,
focus loss, close or 60 seconds of inactivity clears the entry and ends
setup without submitting it. The supervisor must leave the account locked
on cancellation. No action here changes the Android PIN.

### Supervisor contract

1. Offer this only on a verified, fresh Akita RAM boot with a locked account.
   Serialize setup against the existing [seat launcher](../SEAT.md). Keep
   the one-shot marker, lock and idle protection intact. Isolate a trusted
   Phoc with only the intended display and touchscreen. Exclude other
   clients, capture, remote input and untrusted processes sharing the UID.
2. As root, create an unnamed Linux `AF_UNIX` `SOCK_SEQPACKET` socketpair.
   Set `SO_PASSCRED` on the receiving end **before** starting the UI and
   shut down that end for writing. Fork the child directly. Give it only
   null standard streams and the other endpoint on inherited descriptor
   3. Close unused copies, drop groups and privileges, then exec the client
   as `handset` (UID 1000) with a clean environment containing
   `XDG_RUNTIME_DIR=/run/user/1000` and `WAYLAND_DISPLAY=wayland-0`.
   The UI requires a private mode-0700 directory and an owned socket.
3. [client.c](client.c) checks the socket type, both unnamed addresses and
   the root creator's PID against its direct parent. It shuts down reading
   and makes the descriptor nonblocking and close-on-exec. A match and
   explicit confirmation produce one packet of 8–12 ASCII digits followed
   by a single newline. Exit 0 means submission only, 2 means cancellation
   and 1 means failure. The client receives no acknowledgment.
4. Bound the entire session. Require one complete packet, no extra data,
   EOF and a clean exit 0. Validate `SCM_CREDENTIALS` from `recvmsg` against
   the launched PID and dropped UID/GID. Reject missing or truncated data
   or credentials. `SO_PEERCRED` reflects socket creation and cannot
   authenticate the child after the UID change. On cancellation expect
   no packet. Fail closed on any other result.
5. Tear down the compositor, confirm seat release and recheck all guards
   before handing input to the fixed launcher. Keep the PIN out of process
   arguments, environment, files, logs and named IPC. The supervisor owns
   recovery on partial failure and must verify locked startup independently.

The client cannot authenticate a compositor by its socket path or prove
that a human supplied the touches. The offline checks exercise no real
accounts, device input, supervisor lifecycle or screen unlock.
