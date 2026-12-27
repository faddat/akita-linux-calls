# Akita CP driver study

**Offline compile and host tests only.** The pinned kernel has no reviewed
Zuma modem PCIe controller or two-lane PHY match. This study prevents
the Akita fallback from reaching setup in the experimental build and
checks what memory attributes the existing Linux code would request.
It provides no working modem or flashable output. Nothing in the normal
kernel or image recipe applies these patches.

## Reproduce

Use a trusted, already prepared ARM64 Debian build of
[Linux 03014b76](https://github.com/omamobile/linux-omamobile/tree/03014b76eb5179e5058bca601d03c3125556d1b6)
with the pinned #313 and #330 changes and configuration from the
[combined compile check](../../kernel/build-display-aoc-modem-check.sh).
Set `KERNEL_SRC` to that source tree and `OUT` to its separate kernel
output directory. Keep the generated headers, `.config` and the
four Kbuild `.o.cmd` records. The recipe was tested with Python 3.13,
Debian LLVM 19.1.7 including `llvm-objcopy`, GNU patch, `dtc`, `cc`,
the kernel's libfdt headers and the system `libfdt.so.1`.

From the project root, with a temporary directory outside all three trees,
run

```sh
python3 -B cellular/driver-study/check.py --kernel "$KERNEL_SRC" --out "$OUT"
```

The runner checks the [driver file hashes](../contract/sources.sha256),
overlay digest, generated CPIF options and normalized Kbuild compiler
commands. A changed source, toolchain recipe or configuration can require
fresh review. It takes compiler arguments from the verified records,
drops dependency generation and redirects compilation to scratch. All
patches apply with zero fuzz to temporary copies. No network, modules,
firmware, radio service, hardware access or kernel rebuild is involved.

## What the patches establish

1. [Reject fallback matches](0001-refuse-unverified-cp-fallback.patch).
   With `AKITA_CPIF_STUDY` defined, the
   [CP host](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/pci/controller/dwc/pcie-gs201-cp.c#L2469-L2481)
   and [PHY](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/phy/samsung/phy-zuma-pcie.c#L791-L808)
   probes return `-EOPNOTSUPP` for the Akita study's Zumapro fallbacks
   before resource setup. The one-lane Wi-Fi PHY stays outside the guard.
   No new compatible string or hardware operation is added.
2. [Check the noncoherent profile](0002-validate-cpif-noncoherent-memory.patch).
   The same private define adds early checks in the Akita CPIF and shared
   memory probes. Both packet directions must be present, both hardware
   I/O coherency flags must be clear, and all six packet cache flags
   must be clear. The legacy split and CP-provided memory map must be
   off. IPC must have exactly one matching region index and an explicit
   noncached flag. Inconsistent input returns `-EINVAL`. Even consistent
   input returns `-EOPNOTSUPP` before setup.
3. [Exercise write-combine mappings](0003-disabled-akita-write-combine.patch).
   This patch targets a scratch copy of the project's
   [modem include](../../out/akita-modem.dtsi). The two disabled DTBs
   use the prepared Akita board plus this include. A complete comparison
   of the parsed trees permits exactly nine changed cells, the eight
   packet settings and IPC cache flag. All modem nodes stay disabled.
   The [contract check](../contract/README.md) still reports both
   fallback matches for the alternate memory profile.

## Measured results

The ARM64 check compiled each of the four translation units three times.
The pristine and patched default-off objects had identical `.text`
sections for all four. Only the private study builds contained the guard
diagnostics. This comparison covers the main instruction section, with
no claim about full object identity, linking or boot.

The [host fixture](fixture.c) runs the patch predicates through a small
[libfdt adapter](shim/linux/of.h). It checks both CP fallbacks, the
unrelated Wi-Fi PHY, the root compatible and malformed or missing memory
properties. It also tests actual [packet mapping helpers](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/link_rx_pktproc.h#L338-L357)
and [IPC mapping helpers](https://github.com/omamobile/linux-omamobile/blob/03014b76eb5179e5058bca601d03c3125556d1b6/drivers/soc/google/cpif/shm_ipc.c#L382-L423)
from the hash-checked source. Those helpers compile in scratch against
[recording stubs](mapping-test.h) with an opaque local token in place
of any physical address. All six packet subregions and IPC requested
write-back on the original and write-combine on the candidate. The test
also exercised packet bounds, mapping release and IPC reuse.

A passing test means these software checks reproduced. It does not
establish the correct DMA attributes for Akita, ordering under load,
link power management or working service. The original factory-derived
cache flags remain unchanged in the project. The
[porting checklist](../contract/PORTING.md) identifies the outstanding
hardware evidence and runtime work.
