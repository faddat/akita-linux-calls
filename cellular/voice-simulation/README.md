# Simulated IMS calls on Manjaro ARM

The real Omamobile MMD Voice and Call interfaces handled four call flows
and two failure cases on an isolated ARM64 Linux builder. The same checks
passed with the Debian 13 runtime and the [Manjaro ARM runtime](../../rootfs/README.md)
(Python 3.11.7, PyGObject 3.46.0, GLib 2.78.4 and D-Bus 1.14.10).

A Gio client talks to the real `omamobile-mmd` on a private D-Bus. MMD sends
call requests to the real `omamobile-sitd`, whose only modem endpoints are
the two Unix sockets of `tools/sit-sim`. The simulator supplies all identities,
registration, bearers and call indications. The client uses the two fictional
fixtures already in the pinned upstream tests. There is no number, bus or
modem argument.

## What passed

| Scenario | Observed behavior |
| --- | --- |
| Outgoing | `CreateCall` creates an idle object. `Start` produces dialing then active. `Hangup` reaches terminated. |
| Incoming, remote end | The simulator rings. `Accept` reaches active. A simulator release reaches terminated without a local hangup. |
| Decline | `Hangup` while ringing reaches terminated without answer or active state. |
| Incoming, local end | `Accept` reaches active. Local `Hangup` reaches terminated. |
| Data connected without IMS | `CreateCall` succeeds, but `Start` returns `WrongState`. The object terminates with an error. No dial request reaches the simulator. |
| Hangup acknowledged without release | A second hangup returns `InProgress`. The call stays active until SITD's 12-second deadline. SITD exits and retains the ownership record inside the fixture. MMD withdraws the modem without reporting a successful termination. There is one hangup request. |

The test compares call direction, state and reasons with D-Bus signals,
SITD status, public state redaction and the live-call record. It rejects
duplicate starts, answers and hangups, verifies `CallAdded` and `CallDeleted`,
checks `ListCalls` against the `Calls` property and verifies the old object
is inaccessible after deletion. The simulator transcript must show the
expected call requests in order with no protocol violations.

## Detecting IMS voice before a call

**Use SITD's `modem.voice` boolean.** The same value appears in
`modem.ready`. Read it from SITD's `status` reply, its `subscribe` stream or
the `modem` object in its redacted `state.json` when accessible. The default
published location is `/run/omamobile-sit/state.json`. The harness only
reads its own private copy. A missing or unreadable status means readiness
is unknown. The timestamp marks a state change, so it cannot establish that
the daemon is still alive. Handle service loss and call start errors even
after a positive check.

In the [pinned SITD service](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-modem-sit/lib/service.py#L785-L810),
voice requires IMS registration state 2 and the low bit (`0x01`) set in
`features`. The dial path checks the same condition with `ready(1)`.
`modem.ims=registered` can mean SMS alone. The public snapshot is
republished when status changes. Directory permissions still apply.

The [pinned MMD bridge](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-mmd/lib/bridge.py#L55-L97)
receives the status stream but omits the voice flags. It derives
`EmergencyOnly` from SIM readiness, `RegistrationState` from packet
registration and `CONNECTED` from a registered modem with a data bearer.
The pinned [Voice interface](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-mmd/lib/mm_api.py#L203-L210)
exports only `Calls` and `EmergencyOnly`. The regression checks these D-Bus
properties and both SITD views before creating a call or injecting a ring.

| Stock simulator | SITD voice / ready | SITD IMS | MMD state / 3GPP / EmergencyOnly |
| --- | --- | --- | --- |
| Normal | true / true | registered | connected / home / false |
| No IMS registration | false / false | failed | connected / home / false |

## Separate offline D-Bus experiment

After the stock cases finish, `install_fixture_extension()` in
[check_voice.py](check_voice.py) changes only the private tmpfs copies of
the simulator and MMD. The simulator can then announce an SMS-only or
voice-plus-SMS IMS registration. The experimental MMD exposes the existing
SITD voice boolean as a read-only `XFixtureVoiceReady` property on its
private Voice interface. SITD remains unchanged. This property exists only
in the experiment. The stock MMD runs verify its absence.

The extra test starts without IMS, then switches between SMS only,
voice plus SMS and SMS only again. It checks the property, the true and
false `PropertiesChanged` notifications and both SITD status views.
Both runtimes passed. The data bearer stayed connected throughout and
`modem.ims` remained `registered` while voice changed from false to true
and back to false. The extra test made no calls and sent no messages.

## Reproduce offline

On a disposable Linux builder, run as a **non-root user** with the
[pinned Omamobile source](../OMAMOBILE-BUILD.md) at
`a82ee83a248784fe6cb8bd1c4b726eae1473d6e9`. The wrapper checks a digest
of the copied simulator, MMD 0.1.5 and modem-sit 0.3.58 sources before use.
The files must match the pin, including the Python libraries in both packages
and the MMD test helper. Provide a trusted merged-`/usr` runtime for the same
CPU architecture with Python 3, PyGObject/Gio, D-Bus and `setpriv`.
The builder also needs Bash, GNU coreutils, util-linux, awk, iproute2,
unprivileged user namespaces, tmpfs and procfs with `subset=pid`.

From this project's root, run the default builder runtime or provide the
unpacked Manjaro ARM root as the second argument.

```sh
./cellular/voice-simulation/run-private.sh /path/to/omamobile
./cellular/voice-simulation/run-private.sh /path/to/omamobile /path/to/manjaro-arm-root
```

Each invocation pins one CPU and creates new user, mount, network, IPC and
PID namespaces. It checks all namespace changes, requires only loopback
(down) and empty IPv4 and IPv6 route tables, then builds a 32 MiB temporary
root. Only the selected runtime's `/usr` is mounted read-only, alongside a
private process view and `/dev/null` and `/dev/urandom`. The root starts
with empty `/run` and `/sys`. The wrapper drops all capabilities and enables
no-new-privileges before running the harness. It rejects missing isolation
or source drift. There is no sudo fallback.

Both D-Bus addresses point to the private fixture socket. The upstream
test helper starts MMD with its offline `--no-polkit` option. SITD uses
`unix:ipc0`, `unix:router`, boot mode `none` and audio card `none`. The
harness prints only test outcomes and discards the temporary filesystem,
including logs, call records and sockets, at exit.

This exercises userspace signaling only. There was no Pixel boot, modem
hardware, firmware, physical SIM, eSIM, carrier network, voice media,
emergency call, live system bus, dialer UI or production authorization test.
