# Akita S5300 data path, offline comparison

**The normal Akita DTB has no CPIF path.** The two separate modem study
DTBs describe the expected character ports and raw-IP links. Both have
two unresolved PCIe matches and three memory coherency discrepancies. The
host, PHY, modem, CPIF and shared-memory nodes remain disabled. No device
was opened and no modem, service or network was started.

See the [kernel comparison and porting checklist](PORTING.md) for the
write-combine experiment, the two outstanding driver matches and the
limits of the newer Pixel 8 Pro data tests.

## Reproduce

Use the private build from the [combined compile check](../../kernel/README.md)
and an extracted [Omamobile userspace checkout](https://github.com/omamobile/omamobile/tree/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9).
Run from this repository root. Use the build's generated `.config`, including
the effects of Kconfig dependencies. A config fragment alone is insufficient.

```sh
python3 -m cellular.contract \
  --kernel "$KERNEL_SRC" --omamobile "$OMAMOBILE_SRC" \
  --config "$OUT/.config" --dtb "$OUT/akita-display-audio-modem-check.dtb"
python3 -m unittest cellular.tests.test_contract -v
```

The command checks [file digests](sources.sha256) for 15 reviewed
[kernel](https://github.com/omamobile/linux-omamobile/tree/03014b76eb5179e5058bca601d03c3125556d1b6)
and 12 userspace files before applying a hand-reviewed model. It reads
trusted build inputs and never imports upstream Python or sources shell
files. It checks selected sources only. To change pins, review the
model against the new code before changing the digest list.

Expect **exit 1** for the five current findings. Exit 2 indicates missing,
changed or invalid inputs. No result establishes operational readiness.
The tests expect these five findings and reject additional regressions.
The DTB mutation tests use `out/study.dtb` after the [offline study
build](../../README.md#build-and-test-the-offline-study). They skip without it.

| Checked DTB | Port matches | Raw-IP matches | Findings |
| --- | ---: | ---: | --- |
| Combined build's `zuma-akita.dtb` | 0/5 | 0/30 | No modem tree |
| `akita-audio-modem-check.dtb` | 5/5 | 30/30 | Host, PHY, IPC, downlink and uplink |
| `akita-display-audio-modem-check.dtb` | 5/5 | 30/30 | Same five |
| Local `out/study.dtb` | 5/5 | 30/30 | Same five |

These comparisons used the combined build's config. The normal lab kernel
also omits the CP interface modules.

## What the driver would expose

The [CPIF parser](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/modem_main.c#L491-L553)
expands a multi-channel declaration by appending a zero-based index and
adding it to the base channel. The 17 I/O declarations expand to 54
entries. The checker tests the following subset against the
[channel definitions](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/gs-include/dt-bindings/soc/google/exynos-cpif.h)
and [registration code](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/modem_io_device.c#L710-L787).

| Endpoints | SIT channels | Consumer |
| --- | --- | --- |
| `umts_boot0`, `umts_rfs0` | 241, 41 | [Modem profile](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-modem/profiles/modem.conf#L46-L53) and CP state client |
| `umts_ipc0`, `umts_router` | 245, 21 | [SIT defaults](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-modem-sit/lib/paths.py#L34-L38) |
| `umts_ipc1` | 246 | [Optional second stack](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-modem-sit/lib/esim.py#L62-L65) |
| `rmnet0` through `rmnet29` | 181–210 | [Raw-IP](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/net_io_device.c#L362) data links |

The compile-only config includes `CH_EXTENSION`, which selects the
[extended SIT packet range](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/include/exynos_ipc.h#L162-L170),
and both packet processors. Four downlink queues have dedicated MSI
interrupts. Two uplink queues share the packet memory reservation with
downlink. The six metadata, descriptor and data ranges fit without overlap.
The [uplink driver](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/link_tx_pktproc.c#L445-L467)
uses the downlink region's base for uplink offsets.

## What still prevents a usable data path

1. **Kernel integration.** The [CP host](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/pci/controller/dwc/pcie-gs201-cp.c#L2469-L2481)
   and [Gen3 x2 PHY](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/phy/samsung/phy-zuma-pcie.c#L800-L808)
   match only the candidate's Zumapro fallbacks. Both packet directions
   request hardware I/O coherency and cache all three ranges. The host
   lacks `samsung,sysreg`. The matching driver [skips coherency setup](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/pci/controller/dwc/pcie-gs201-cp.c#L1245-L1246)
   in this case. The IPC region separately requests write-back caching.
   Cacheable metadata and descriptors also rule out simply
   clearing the coherency flags under the [downlink](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/link_rx_pktproc.c#L1877-L1886)
   and [uplink](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/link_tx_pktproc.c#L426-L440)
   checks. Akita needs a reviewed controller, PHY and DMA coherency design.
2. **Modem boot and registration.** The [Akita package](../OMAMOBILE-BUILD.md#akita-modem-policy-dependency)
   lacks the modem and SITD policy providers. Its firmware, NV handling,
   CP startup, SIM registration and data session are unverified.
3. **IP connectivity.** [SITD](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-modem-sit/lib/service.py#L785-L796)
   reports data from a bearer ownership record that can be [written before setup](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-modem-sit/lib/data_call.py#L533-L545).
   [MMD](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-mmd/lib/bridge.py#L288-L295)
   reports a fixed `rmnet0` and [rejects data control](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-mmd/lib/bridge.py#L501-L528).
   [NetworkManager leaves these links unmanaged](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-modem-sit/networkmanager/90-omamobile-rmnet.conf).
   The separate [SIT data helper](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/packages/omamobile-modem-sit/lib/data_network.py#L184-L264)
   tries the bearer context ID minus one first, then the other links
   among `rmnet0` through `rmnet7`. It needs an active IPv4-capable bearer,
   carrier DNS and a successful interface-bound probe. A later attended
   test must verify the actual selected link, route, DNS and traffic
   independently of MMD's connected state.
