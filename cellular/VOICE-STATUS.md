# Interpreting the SITD IMS voice indicator

The regular [cellular probe](readiness.py), staged as
`/usr/local/bin/akita-cellular-status`, adds one line for SITD.
It describes a recent published snapshot. It cannot establish whether a
call would work, whether SITD is still running, or whether audio is routed.

| Result | Meaning |
| --- | --- |
| `SITD IMS voice indicator: yes` | SITD reported both voice and ready, registered IMS, radio on, SIM ready and home or roaming packet registration. |
| `SITD IMS voice indicator: no` | A recent running-stage snapshot explicitly reported both voice and ready false. This can occur with connected data or SMS-only IMS. |
| `SITD IMS voice indicator: unavailable` | Evidence is absent, inaccessible, too old, inconsistent, unexpected or unsafe to read. |

**Freshness is a local policy.** Both the JSON `updated` value and the
file modification time must fall within the last 60 seconds, using whole
seconds on the local wall clock. Future values also fail. SITD polls the
network periodically but [publishes only when status changes](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-modem-sit/lib/service.py#L861-L872).
A stable registration can therefore yield `unavailable` after one minute.
This is not evidence of lost registration. Conversely, a recent snapshot
can briefly outlive a crashed process. A clock adjustment can also affect
the result.

[Upstream SITD](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-modem-sit/lib/service.py#L785-L809)
sets both `modem.voice` and `modem.ready` from IMS state 2 and feature mask
`0x01`. The general `modem.ims` field may be registered for SMS alone.
Connected data, an LTE icon and the existence of a ModemManager Voice
interface provide no substitute for those two booleans.

The voice check reads only `/run/omamobile-sit/state.json`. The runtime
directory must be root-owned and exclude group and other writes. Access
can be restricted by directory traversal permissions even with a mode
0644 file. The reader refuses symlinks, hard links, nonregular files,
unexpected ownership or mode, files larger than 64 KiB, duplicate JSON
keys and malformed snapshots. It emits only the fixed labels above.
It ignores runtime path overrides, never opens the private socket or
persistent state, and sends no voice or modem commands. Redirecting
sysfs or procfs for a fixture omits this host check.

Run the offline tests from the project root with
`python3 -m unittest discover -s cellular/tests -p test_readiness.py`.
They use temporary files and mock commands. The [voice simulator](voice-simulation/README.md)
documents the separate upstream stack checks.
