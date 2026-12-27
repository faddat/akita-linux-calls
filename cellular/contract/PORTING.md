# What is still missing for Akita LTE

**No reviewed Akita hardware configuration emerged from this comparison.**
All five modem nodes remain disabled. The driver has a documented alternative
memory mapping that can be checked in software. Native controller and PHY
support, power management and an Akita data test remain open.

## Upstream source check

On 2026-12-27, the following six-file check covered the CP host and PHY
drivers, their bindings, `zuma.dtsi` and `zuma-akita.dts`. The last column
counts the three Akita declarations for the modem, CPIF and shared memory.
The nine indicators describe source declarations only.

| Kernel snapshot | Distinct Zuma driver matches | Zuma binding names | SoC host and PHY | Akita declarations |
| --- | ---: | ---: | ---: | ---: |
| [Build pin](https://github.com/omamobile/linux-omamobile/tree/03014b76eb5179e5058bca601d03c3125556d1b6) | 0/2 | 0/2 | 0/2 | 0/3 |
| [Published branch snapshot](https://github.com/omamobile/linux-omamobile/tree/7ac3b99b38a0300529c30196aaa546f486950be8) | 0/2 | 0/2 | 0/2 | 0/3 |
| [Shiba PR 389](https://github.com/omamobile/linux-omamobile/pull/389) at [c7e4b76d](https://github.com/carsaka/linux-omamobile/tree/c7e4b76d82f195c6e57fd1767a4fa4c4684596a9) | 0/2 | 2/2 | 2/2 | 0/3 |
| [Zumapro PR 425](https://github.com/omamobile/linux-omamobile/pull/425) at [01aad977](https://github.com/marksikorsky/linux-omamobile/tree/01aad9776f07c7eb0f2fa38d152790a7999ee1b6) | 0/2 | 0/2 | 0/2 | 0/3 |

PR 389 proposes compatible fallbacks for Pixel 8. It leaves both driver
match tables unchanged. PR 425 changes PHY and controller reset sequencing
and has no Akita wiring. Neither was applied. To inspect a newer extracted
kernel from the project root, run

```sh
python3 -m cellular.contract.upstream --kernel "$KERNEL_SRC"
```

This check deliberately works outside the [pinned model](README.md). It
recognizes plain C match tables referenced by `.of_match_table`, flags
shared match data, and looks for literal compatible names in the expected
binding and DTS files. It does not preprocess source, resolve includes or
validate schemas. A refactor can need manual review. Exit 1 lists missing
indicators, 2 means unreadable or unfamiliar input, and 0 means the
declarations warrant review. No exit status certifies driver behavior.

## Model the no-IOCC path without producing a DTB

The four local Akita factory trees in the [stock comparison](../../README.md#compare-with-the-factory-image)
agree on hardware I/O coherency (IOCC) for both packet directions and
cached IPC memory. The Linux study retains those flags. Its CP host has
no `samsung,sysreg`, so the [matching host driver](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/pci/controller/dwc/pcie-gs201-cp.c#L2172-L2185)
does not acquire the shareability register. A matching stock property
alone cannot establish that Linux configures the hardware the same way.

The [CPIF Kconfig](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/Kconfig#L51-L62)
and [downlink checks](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/link_rx_pktproc.c#L1820-L1836)
document an alternative for a link without IOCC. The
[packet mapper](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/link_rx_pktproc.h#L332-L344)
and [shared memory mapper](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/shm_ipc.c#L376-L414)
select write-combine mappings for noncached ranges. IPC is independent.
With the study's [legacy raw split disabled](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/link_device.c#L3852-L3861),
the IPC cache flag controls the whole IPC region.

```sh
python3 -m cellular.contract --compare-noncoherent \
  --kernel "$KERNEL_SRC" --omamobile "$OMAMOBILE_SRC" \
  --config "$OUT/.config" --dtb "$OUT/akita-display-audio-modem-check.dtb"
```

This compares the original with an in-memory copy using the documented
noncoherent branch for IPC and both packet processors. It models nine
boolean changes across two property dictionaries. It preserves all
addresses, reserved memory, queue counts, controller and PHY names, GPIOs
and status flags. It leaves GNSS outside the study. The comparison refuses
a changed baseline or an incompatible CPIF buffer manager or IOMMU profile.

On both disabled build candidates and the local study, the three memory
findings disappear in the model. Both fallback-only matches remain.
The original result stays **exit 1**. This exercises a Python model of
the driver's configuration checks. It cannot establish DMA visibility,
correct ordering or device behavior. There is no generated overlay or
modified DTB to install.

## Porting checklist

- [ ] Establish a reviewed channel-0 controller and Gen3 x2 PHY binding
  and driver implementation for Zuma. The [existing Zuma PHY](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/phy/samsung/phy-zuma-pcie.c#L791-L808)
  uses one-lane Wi-Fi operations. The two-lane operations are selected
  under Zumapro. An additional name alone does not establish equivalence.
- [ ] Check the compiled Akita board against the accepted schemas and
  independent Akita data. Verify reset, power, clock, interrupt and memory
  ownership. The [host binding](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/Documentation/devicetree/bindings/pci/google,gs201-pcie-cp.yaml#L124-L144)
  requires a single owner for the control lines. Keep the study disabled.
- [ ] Document the actual DMA model for IPC and both packet directions,
  including ordering and mappings across boot, queue traffic and wake.
  Establish how the host provides coherency or verify the noncoherent
  path on Akita. No guessed register or other board's policy is used here.
- [ ] Resolve runtime link idle, wake, shutdown and thermal behavior.
  The [December 19–20 Husky report](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/device/husky/NOTES.md#L23-L37)
  documented IPv4 traffic on one Pixel 8 Pro with local changes. The only
  SIM run without its forced-on PCIe workaround reset the phone. Its
  [test summary](https://github.com/omamobile/omamobile/blob/a82ee83a248784fe6cb8bd1c4b726eae1473d6e9/docs/MODEM-HUSKY.md)
  records unreliable calls and no verified received speech on that phone.
  The exact working modem changes were outside the published kernel.
- [ ] Resolve [Akita device policy](../OMAMOBILE-BUILD.md#akita-modem-policy-dependency),
  owner firmware, guarded NV handling and recovery. The [maintainer's
  reply](https://github.com/omamobile/omamobile/pull/472#issuecomment-8109612595)
  and [December 27 update](https://github.com/omamobile/omamobile/issues/1271#issuecomment-8120414969)
  supersede the earlier Husky hold and cover staged contributor tests.
  They grant no authorization for this phone. Any later attended work
  needs independent permission, verified backups and stop conditions.
- [ ] Verify SIM registration, the actual selected data link, routing,
  DNS and application traffic independently. Validate voice over IP
  separately from IMS voice, call audio and emergency service.
