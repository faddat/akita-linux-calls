# Offline peer checks in ARM64 QEMU

Run the [peer lab](../) on a Mac or Linux host with Python 3.11+ and
`qemu-system-aarch64`. The guest has three CPUs, 768 MiB RAM, a virtual
random-number source and a private serial console. It has no network
adapter, disk, audio device, monitor or shared folder. The relay and both
chat helpers communicate only over guest loopback.

## Build the private bundle

On Debian 13 ARM64, use an ordinary account with the running kernel's
matching image and modules, `busybox-static`, Python 3.13 with its standard
library, OpenSSL, util-linux, iproute2, kmod and dpkg already installed.
The kernel needs unprivileged user and network namespaces and IPv4 and
IPv6 policy routing.

Supply trusted static Linux ARM64 executables of at most 32 MiB each.
Use the [separate lab helper](../prepare.py) with voice enabled and the
Iroh relay 1.7.0 server. Record both lowercase SHA-256 digests independently.
Never distribute the test helper as an application. From the repository
root, choose a new output directory outside the checkout under a private
parent owned by your account with mode `0700`.

```sh
python3 -IB iroh/chat/tests/peer_lab/vm/build.py /absolute/private/bundle \
  --helper /absolute/mm-chat-peer-lab --helper-sha256 "$HELPER_SHA256" \
  --relay /absolute/iroh-relay --relay-sha256 "$RELAY_SHA256"
```

Keep the bundle private. Its directory must have mode `0700` and its only
files must be `Image`, `runtime.cpio` and `SHA256SUMS`, each a regular file
owned by the runner's account with mode `0600` and one link. Use canonical
absolute paths. The manifest detects changes during transfer. Anyone who
can replace the whole bundle can also replace the manifest, so boot only
your trusted build.

## Run one experiment

From the repository root on the host, use the same trusted checkout as
the builder. Each command boots a fresh guest.

```sh
vm=iroh/chat/tests/peer_lab/vm
python3 -IB "$vm/run.py" /absolute/private/bundle
python3 -IB "$vm/run.py" /absolute/private/bundle --handover
python3 -IB "$vm/run.py" /absolute/private/bundle --voice-handover
```

* The default runs the four-session suite with synthetic voice. This
  covers consent, distinct session identities, direct and relayed paths,
  mute, resume, two-way text and acknowledgments.
* `--handover` interrupts UDP during one text chat. Both endpoints must
  switch to the relay and keep exchanging messages after UDP is restored.
  Iroh may keep using the working relay.
* `--voice-handover` interrupts UDP during an active synthetic call. The
  call must recover on the relay. UDP is restored **after hangup**, while
  the same text chat remains open. A pass allows an audio gap.

The runner selects HVF on Apple Silicon, KVM on supported ARM64 Linux
hosts and TCG elsewhere. Use `--accel hvf`, `--accel kvm` or `--accel tcg`
to override that choice. Software emulation may miss real-time deadlines.

The host verifies a private copy and appends a small initramfs containing
[PID 1](init) and the current unmodified [test sources](run.py). After
checking the virtual board and its hardware inventory, PID 1 drops to UID
and GID 1000 with no supplementary groups. The test creates fresh user
and network namespaces, verifies isolation, then brings up loopback.
Keys, certificates, invites and test data remain inside the guest. Only
fixed results reach the terminal. The host bounds console data and waits
up to five minutes for the expected checkpoints and a clean exit.

The mock tests below need no bundle or emulator. Passing them verifies the
runner's host-side behavior. A successful guest run tests controlled route
changes within one machine. Public relay availability, carrier NAT and
physical audio quality require separate testing.

```sh
python3 -IB iroh/chat/tests/peer_lab/vm/test_run.py
```
