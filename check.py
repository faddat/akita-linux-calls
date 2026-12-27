"""Cross-check the compiled akita candidate against the four stock trees."""

from stock import STOCK
from build import OUT, build
from tree import tree, refs, nums, string

HOST = "/soc@0/pcie@12100000"
MODEM = HOST + "/modem"
AOC = "/soc@0/aoc@154b0000"
SPI = "/soc@0/usi@111c00c0/spi@111c0000"
AMPS = [SPI + "/amplifier@" + i for i in "01"]
OFF = [
    HOST,
    MODEM,
    "/soc@0/phy@12140000",
    "/cpif",
    "/cp-shmem",
    "/firmware/power-management/pmic-2",
    AOC,
    SPI,
    "/sound-aoc",
    "/soc@0/usi@111c00c0",
    "/soc@0/gsa@16490000",
    "/soc@0/sysmmu@19090000",
    "/soc@0/mailbox@15200000",
    "/soc@0/mailbox@15220000",
    "/soc@0/mailbox@15240000",
    *AMPS,
]


def same(actual, expected, field):
    if actual != expected:
        raise ValueError(f"{field}: {actual!r} != {expected!r}")


def pin(handles, cells):
    bank, bit, *_ = cells
    return handles[bank].split("/")[-1].removesuffix("-gpio-bank"), bit


def check(linux, stock):
    for path in OFF:
        same(string(linux[path]["status"]), "disabled", path)
    lref, sref = refs(linux), refs(stock)
    cp = stock["/cpif"]
    same(string(cp["mif,name"]), "s5300", "modem")
    same(string(linux[MODEM]["compatible"]), "samsung,s5300-modem", "CP driver")
    oldhost = stock["/pcie@12100000"]
    irqs = nums(oldhost["interrupts"])
    same(
        nums(linux[HOST]["interrupts"]),
        tuple(v for i, v in enumerate(irqs) if i % 4 != 3),
        "PCI IRQs",
    )
    ranges = nums(oldhost["ranges"])
    same(ranges[3], 0, "PCI upper address")
    same(nums(linux[HOST]["ranges"]), ranges[:3] + ranges[4:], "PCI ranges")
    cpins = {}
    for name, data in cp.items():
        if name.startswith("gpio_"):
            key = name[5:].removesuffix("_n").replace("wake_up", "wakeup")
            key = (
                key.replace("cp2ap_cp_ps_hold", "cp2ap_ps_hold").replace("_", "-")
                + "-gpios"
            )
            cpins[key] = pin(sref, nums(data))
    same(len(cpins), 11, "pin count")
    same(
        {
            k: pin(lref, nums(v))
            for k, v in linux[MODEM].items()
            if k.endswith("-gpios")
        },
        cpins,
        "pin map",
    )
    ignored = {
        "status",
        "pinctrl-0",
        "pinctrl-names",
        "google,clk-buffer",
        "cpboot_spi_bus_num",
    }
    common = {
        k: v for k, v in cp.items() if k not in ignored and not k.startswith("gpio_")
    }
    same(
        {k: v for k, v in linux["/cpif"].items() if k != "status"},
        common,
        "CPIF properties",
    )
    io = {p: n for p, n in linux.items() if p.startswith("/cpif/iodevs/")}
    same(len(io), 17, "I/O devices")
    same(
        io,
        {p: n for p, n in stock.items() if p.startswith("/cpif/iodevs/")},
        "I/O devices",
    )
    memory = [linux[lref[h]]["reg"] for h in nums(linux[MODEM]["memory-region"])]
    original = [
        stock[sref[h]]["reg"] for h in nums(stock["/cp_shmem"]["memory-region"])
    ]
    same(memory, original[:3], "modem memory")
    same(nums(original[3]), (0, 0x197FD000, 0x3000), "unmapped stock AoC voice window")
    regions = {
        string(v["region,name"]): v
        for p, v in stock.items()
        if p.startswith("/cp_shmem/regions/")
    }
    regions.pop("VSS_AOC")
    same(
        {
            string(v["region,name"]): v
            for p, v in linux.items()
            if p.startswith("/cp-shmem/regions/")
        },
        regions,
        "shared memory layouts",
    )
    for key in ("board-id", "board-rev"):
        same(linux[AOC]["google," + key], stock["/aoc@17000000"]["aoc-" + key], key)
    stockbus = "/spi@111C0000"
    same(
        pin(lref, nums(linux[SPI]["cs-gpios"])[1:]),
        pin(sref, nums(stock[stockbus]["cs-gpios"])[1:]),
        "amp CS",
    )
    stockamps = [stockbus + "/cs35l41@" + i for i in "01"]
    for path, old in zip(AMPS, stockamps):
        a, b = linux[path], stock[old]
        for k in ("reg", "compatible", "spi-max-frequency", "#sound-dai-cells"):
            same(a[k], b[k], path + " " + k)
        same(
            pin(lref, nums(a["reset-gpios"])),
            pin(sref, nums(b["reset-gpios"])),
            "amp reset",
        )
        same(
            pin(lref, nums(a["interrupts-extended"])),
            pin(sref, nums(b["interrupt-parent"]) + nums(b["interrupts"])),
            "amp IRQ",
        )
    streams = {
        string(v["stream-name"]): p for p, v in stock.items() if "stream-name" in v
    }
    links = {string(v["link-name"]): p for p, v in linux.items() if "link-name" in v}
    same(len(links), 54, "audio links")
    same(
        set(streams) - set(links),
        {"dp_dma nohost playback", "DP_DMA_RX Playback"},
        "omitted links",
    )
    for key, p in links.items():
        q = streams[key]
        ph, port = nums(linux[p + "/cpu"]["sound-dai"])
        same(lref[ph], AOC, key)
        same((port,), nums(stock[q]["id"]), key)
        same(port, nums(stock[q + "/cpu"]["sound-dai"])[1], key + " port")
        same(
            {k: v for k, v in linux[p].items() if k != "link-name"},
            stock.get(q + "/daifmt", {}),
            key + " format",
        )
        if key.startswith("TDM_0_"):
            for dt, path, handles, amps in [
                (linux, p, lref, AMPS),
                (stock, q, sref, stockamps),
            ]:
                cells = nums(dt[path + "/codec"]["sound-dai"])
                same(
                    [(handles[h], i) for h, i in zip(cells[::2], cells[1::2])],
                    [(amp, 0) for amp in amps],
                    key,
                )
    return f"{len(common)} CPIF fields, 17 I/O nodes, 11 GPIO locations, 54 audio links, 2 amps, {len(OFF)} disabled nodes"


if __name__ == "__main__":
    build()
    candidate = tree(OUT / "study.dtb")
    files = sorted(STOCK.glob("full-base-*.dtb"))
    same(len(files), 4, "stock trees")
    for file in files:
        print(file.name, check(candidate, tree(file)))
    print(
        "Static checks only. No kernel boot, SIM registration, microphone or call test."
    )
