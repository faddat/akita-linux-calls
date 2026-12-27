# SPDX-License-Identifier: GPL-2.0-only
"""Offline checks of the disabled Akita S5300 candidate at the reviewed pins."""

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re

from tree import nums, refs, string

HOST = "/soc@0/pcie@12100000"
PHY = "/soc@0/phy@12140000"
MODEM = HOST + "/modem"
OFF = (HOST, PHY, MODEM, "/cpif", "/cp-shmem")
MULTI = 1 << 13  # IO_ATTR_MULTI_CH in exynos-cpif.h
# Endpoint -> (SIT channel, IPC format, I/O device type).
PORTS = {
    "umts_boot0": (241, 4, 0),
    "umts_rfs0": (41, 1, 1),
    "umts_ipc0": (245, 0, 1),
    "umts_ipc1": (246, 0, 1),
    "umts_router": (21, 1, 1),
}
# Akita advertises 30 of the driver's 31 possible extended data channels.
RMNET = {f"rmnet{i}": (181 + i, 1, 2) for i in range(30)}
MODULES = ("PCIE_GS201_CP", "PHY_ZUMA_PCIE", "EXYNOS_MODEM_IF", "SHM_IPC")
OPTIONS = (
    "SEC_MODEM_S5100",
    "LINK_DEVICE_PCIE",
    "CH_EXTENSION",
    "CP_PKTPROC",
    "CP_PKTPROC_UL",
    "LINK_DEVICE_PCIE_IOCC",
)
PACKET_CACHE = tuple(
    f"pktproc_{direction}_{option}"
    for direction in ("dl", "ul")
    for option in ("use_hw_iocc", "info_rgn_cached", "desc_rgn_cached", "buff_rgn_cached")
)
IPC = "/cp-shmem/regions/ipc"
FALLBACK = {
    label: f"Only the zumapro fallback matches the pinned CP {label} driver"
    for label in ("host", "PHY")
}
NO_COHERENCY = {
    "ipc": "IPC requests write-back caching but the CP host lacks samsung,sysreg",
    "dl": "DL requests hardware coherence but the CP host lacks samsung,sysreg",
    "ul": "UL requests hardware coherence but the CP host lacks samsung,sysreg",
}


def check_sources(kernel: Path, mobile: Path) -> None:
    """Refuse to apply the reviewed model silently to different drivers or clients."""
    manifest = Path(__file__).with_name("sources.sha256")
    for line in manifest.read_text().splitlines():
        digest, name = line.split()
        path = (kernel if name.startswith("drivers/") else mobile) / name
        if not path.is_file() or sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError("unreviewed source")


def cell(node, name):
    (value,) = nums(node[name])
    return value


def endpoints(nodes):
    """Model parse_dt_iodevs_pdata. Only MULTI adds a numeric suffix."""
    result = {}
    used = set()
    for path, node in nodes.items():
        if not path.startswith("/cpif/iodevs/") or path.count("/") != 3:
            continue
        name = string(node["iod,name"])
        channel = cell(node, "iod,ch")
        attrs = cell(node, "iod,attrs")
        fmt = cell(node, "iod,format")
        kind = cell(node, "iod,io_type")
        multi = bool(attrs & MULTI)
        count = cell(node, "iod,ch_count") if multi else 1
        # The reviewed tree has no SBD, dual-SIM-only or region-gated entries.
        if (
            attrs & ((1 << 7) | (1 << 10) | (1 << 11))
            or cell(node, "iod,link_type") != 1
            or not count
            or channel + count > 256
        ):
            raise ValueError("invalid or unsupported channel declaration")
        for index in range(count):
            key = f"{name}{index}" if multi else name
            if key in result or channel + index in used:
                raise ValueError("duplicate endpoint or channel")
            result[key] = channel + index, fmt, kind
            used.add(channel + index)
    return result


def check_packet_layout(nodes):
    """Validate relative offsets, memory ownership and the dedicated queue IRQs."""
    cp, host = nodes["/cpif"], nodes[HOST]
    handles = refs(nodes)
    owner = nodes["/cp-shmem"]
    if "memory-region" not in owner:
        owner = nodes[MODEM]
    regions = nums(owner["memory-region"])
    if len(regions) != 3 or nums(host["memory-region"]) != (regions[1],):
        return False
    banks = [nodes[handles[ref]] for ref in regions]
    if len(set(regions)) != 3 or any("no-map" not in bank for bank in banks):
        return False
    for slot, name, index, size in ((0, "ipc", 3, 0x800000), (1, "msi", 11, 0x1000)):
        region = nodes["/cp-shmem/regions/" + name]
        if (
            cell(region, "region,index") != index
            or cell(region, "region,rmem") != slot
            or cell(region, "region,offset") != 0
            or cell(region, "region,size") != size
            or nums(banks[slot]["reg"])[-1] < size
        ):
            return False
    _, _, capacity = nums(banks[2]["reg"])

    if (
        cell(cp, "pktproc_dl_version") != 2
        or cell(cp, "pktproc_dl_num_queue") != 4
        or cell(cp, "pktproc_ul_num_queue") != 2
        or cell(cp, "pktproc_dl_use_exclusive_irq") != 1
    ):
        return False
    if string(host["interrupt-names"]).split("\0") != [
        "ctrl",
        "msi0",
        "msi1",
        "msi2",
        "msi3",
        "msi4",
    ]:
        return False
    irqs = nums(host["interrupts"])
    if len(irqs) != 18 or len(set(irqs[1::3])) != 6:
        return False

    # link_tx_pktproc.c takes UL offsets from the start of PKTPROC (DL).
    end = 0
    for direction, name, index in (("dl", "pktproc", 7), ("ul", "pktproc-ul", 8)):
        region = nodes["/cp-shmem/regions/" + name]
        start = cell(region, "region,offset")
        size = cell(region, "region,size")
        if (
            cell(region, "region,index") != index
            or cell(region, "region,rmem") != 2
            or start != end
            or start + size > capacity
        ):
            return False
        end = start + size
        cursor = start
        for part in ("info", "desc", "buff"):
            prefix = f"pktproc_{direction}_{part}_rgn_"
            offset, length = cell(cp, prefix + "offset"), cell(cp, prefix + "size")
            if not length or offset < cursor or offset + length > end:
                return False
            cursor = offset + length
    return True


@dataclass(frozen=True)
class Report:
    ports: int
    rmnet: int
    findings: tuple[str, ...]


def audit(nodes, config: str) -> Report:
    """Assess declared paths only. Nothing is opened under /dev, /sys or /run."""
    findings = []
    values = dict(re.findall(r"^CONFIG_(\w+)=(y|m)$", config, re.M))
    missing = [name for name in MODULES if values.get(name) != "m"]
    missing += [name for name in OPTIONS if values.get(name) != "y"]
    if missing:
        findings.append("Compile profile differs for " + ", ".join(missing))
    if nodes[""]["compatible"].split(b"\0")[0] != b"google,zuma-akita":
        raise ValueError("wrong board")
    if any(path not in nodes for path in OFF):
        return Report(0, 0, (*findings, "Incomplete or absent modem tree"))
    if any(nodes[path].get("status") != b"disabled\0" for path in OFF):
        findings.append("Modem study requires all five hardware nodes explicitly disabled")
    cp, host, phy = nodes["/cpif"], nodes[HOST], nodes[PHY]
    if (
        string(cp["mif,name"]) != "s5300"
        or cell(cp, "pci_ch_num") != 0
        or cell(cp, "mif,cp_num") != 0
        or cell(nodes["/cp-shmem"], "cp_num") != 0
        or cell(cp, "mif,capability_check") != 1
        or string(cp["compatible"]) != "samsung,exynos-cp"
        or string(nodes[MODEM]["compatible"]) != "samsung,s5300-modem"
        or string(nodes["/cp-shmem"]["compatible"]) != "samsung,exynos-cp-shmem"
        or any(cell(cp, k) != 1 for k in ("mif,protocol", "mif,modem_type", "mif,link_type"))
    ):
        findings.append("S5300 SIT over PCIe channel zero is not declared as expected")
    if cell(host, "phys") != cell(phy, "phandle"):
        findings.append("CP host does not reference the two-lane PHY")
    for label, node, suffix in (("host", host, "cp"), ("PHY", phy, "gen3x2-phy")):
        compatibles = string(node["compatible"]).split("\0")
        if compatibles == [f"google,zuma-pcie-{suffix}", f"google,zumapro-pcie-{suffix}"]:
            findings.append(FALLBACK[label])
        else:
            findings.append(f"Unexpected CP {label} compatibles for the disabled Akita candidate")

    io = endpoints(nodes)
    ports = sum(io.get(name) == spec for name, spec in PORTS.items())
    rmnet = sum(io.get(name) == spec for name, spec in RMNET.items())
    if ports != len(PORTS):
        findings.append("Missing or incompatible modem, SIT or second-stack character port")
    if rmnet != len(RMNET):
        findings.append("Extended raw-IP rmnet channel map differs from Akita")
    if not check_packet_layout(nodes):
        findings.append("Packet processor memory or queue interrupt layout differs")
    # link_device.c takes a separate path for IPC. With Akita's legacy
    # split disabled, shm_ipc.c maps the whole region using region,cached.
    if cell(cp, "legacy_raw_rx_buffer_cached"):
        findings.append("Split legacy IPC mapping is outside the reviewed Akita model")
    elif cell(nodes[IPC], "region,cached") and "samsung,sysreg" not in host:
        findings.append(NO_COHERENCY["ipc"])
    for direction in ("dl", "ul"):
        prefix = f"pktproc_{direction}_"
        if cell(cp, prefix + "support") != 1:
            findings.append(f"{direction.upper()} packet processor support is absent")
        cached = [cell(cp, prefix + part + "_rgn_cached") for part in ("info", "desc", "buff")]
        iocc = cell(cp, prefix + "use_hw_iocc")
        if iocc not in (0, 1) or any(flag not in (0, 1) for flag in cached):
            raise ValueError("invalid cache flags")
        if any(cached) and not iocc:
            findings.append(f"{direction.upper()} cached regions without hardware coherence")
        elif iocc and "samsung,sysreg" not in host:
            findings.append(NO_COHERENCY[direction])
        elif iocc:
            sysreg, _ = nums(host["samsung,sysreg"])
            if sysreg not in refs(nodes):
                findings.append(f"{direction.upper()} has an unresolved CP host sysreg reference")
    return Report(ports, rmnet, tuple(findings))


def compare_noncoherent(nodes, config: str) -> Report:
    """Exercise only the documented write-combine path, without emitting a DTB.

    This is a counterfactual for the reviewed sources and disabled study.
    A result is never a recommendation for a hardware mapping.
    """
    baseline = audit(nodes, config)
    if (
        set(baseline.findings) != {*FALLBACK.values(), *NO_COHERENCY.values()}
        or any(cell(nodes["/cpif"], key) != 1 for key in PACKET_CACHE)
        or cell(nodes[IPC], "region,cached") != 1
        or re.search(
            r"^CONFIG_(LINK_DEVICE_PCIE_IOMMU|EXYNOS_CPIF_IOMMU|EXYNOS_CPIF_NETRX_MGR)=[ym]$",
            config,
            re.M,
        )
    ):
        raise ValueError("outside the disabled study profile")
    # Copy only the two modified property dictionaries. Do not change
    # compatibles, controller registers, ranges, queues or node statuses.
    uncached = bytes(4)
    model = {
        **nodes,
        "/cpif": {**nodes["/cpif"], **dict.fromkeys(PACKET_CACHE, uncached)},
        IPC: {**nodes[IPC], "region,cached": uncached},
    }
    return audit(model, config)
