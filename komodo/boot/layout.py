# SPDX-License-Identifier: GPL-2.0-only
"""Independent binary checks for this unsigned Komodo v4 lab layout only."""

from dataclasses import dataclass
from pathlib import Path
import stat
import struct


LIMITS = {
    "boot.img": 64 << 20,
    "init_boot.img": 8 << 20,
    "vendor_boot.img": 64 << 20,
    "vendor_kernel_boot.img": 64 << 20,
    "dtbo.img": 16 << 20,
}
ORIGINAL = "7.3.0-rc6-komodo-ram-03014b76"
STAGE1 = "7.3.0-rc6-komodo-ram-stage1-03014b76"
VENDOR_ARGS = "console=tty0 clk_ignore_unused pd_ignore_unused printk.devkmsg=on bootconfig"
BOARD_ID = 0x60806
BOARD_REV = 0x10000
LEGACY = b"\x02\x21\x4c\x18"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def regular(path: Path, limit: int) -> None:
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit,
            f"expected a bounded regular file for {path.name}")


def pad(data: bytes, page: int) -> bytes:
    return data + bytes(-len(data) % page)


@dataclass(frozen=True)
class Payload:
    """Already checked inputs. Only the Linux Image and empty newc were repacked."""

    kernel_lz4: bytes
    empty_lz4: bytes
    ramdisk_lz4: bytes
    dtb: bytes
    selector: bytes
    release: str = ORIGINAL

    @property
    def vendor_cmdline(self) -> str:
        if self.release == ORIGINAL:
            return VENDOR_ARGS
        require(self.release == STAGE1, "unrecognized Komodo kernel release")
        # The complete successful vendor command line in linux-omamobile #454,
        # issuecomment-7932791667. ABL can append further arguments at boot.
        return "gs_decon.stage=1"

    def expected(self, month: str):
        """Construct all expected sections independently from AOSP's writer."""
        for data in (self.kernel_lz4, self.empty_lz4, self.ramdisk_lz4):
            require(data.startswith(LEGACY), "expected legacy LZ4")
        year, mon = map(int, month.split("-"))
        version = (17 << 25) | ((year - 2000) << 4) | mon
        for name, kernel, ramdisk, metadata in (
            ("boot.img", self.kernel_lz4, b"", 0),
            ("init_boot.img", b"", self.empty_lz4, version),
        ):
            # Empty cmdline, reserved words and GKI signature field.
            header = struct.pack("<8s4I16xI1540x", b"ANDROID!", len(kernel), len(ramdisk),
                                 metadata, 1584, 4)
            yield name, pad(header, 4096) + pad(kernel or ramdisk, 4096)
        for name, cmdline, fragment, dtb in (
            ("vendor_boot.img", self.vendor_cmdline.encode(), self.empty_lz4, b""),
            ("vendor_kernel_boot.img", b"", self.ramdisk_lz4, self.dtb),
        ):
            # AOSP's default address fields are serialized metadata. ABL behavior is unknown.
            header = struct.pack(
                "<8s5I2048sI16xIIQ4I", b"VNDRBOOT", 4, 2048, 0x10008000, 0x11000000,
                len(fragment), cmdline, 0x10000100, 2128, len(dtb), 0x11F00000, 108, 1, 108, 0,
            )
            entry = struct.pack("<III96x", len(fragment), 0, 1)  # unnamed PLATFORM
            yield name, b"".join(pad(section, 2048) for section in (header, fragment, dtb, entry))
        table = struct.pack(">16I", 0xD7B7AB1E, 64 + len(self.selector), 32, 32, 1, 32, 4096, 0,
                            len(self.selector), 64, BOARD_ID, BOARD_REV, 0, 0, 0, 0)
        yield "dtbo.img", pad(table + self.selector, 4096)

    def check(self, package: Path, month: str) -> None:
        for name, expected in self.expected(month):
            path = package / name
            regular(path, LIMITS[name])
            require(path.read_bytes() == expected, f"{name} differs from the Komodo lab layout or inputs")
