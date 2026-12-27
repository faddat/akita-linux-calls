#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Prepare a board-specific read-side DECON mode check for a private build."""

import hashlib
import json
import sys
from pathlib import Path


def pinned(file, digest):
    data = file.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise SystemExit(f"Wrong source digest for {file}")
    return data.decode()


def replace_one(source, old, new):
    if source.count(old) != 1:
        raise SystemExit(f"Expected a single occurrence of {old!r}")
    return source.replace(old, new)


def prepare(linux, out):
    driver = linux / "drivers/gpu/drm/google/gs-decon.c"
    base = pinned(driver, "ec66440e9b15ab91d6f3426f736a9ac22ef9ce6efa955b3bf5b3ebaedddb9298")
    modes = pinned(out / "stage-km4.c", "907e834ef9a0546e3e9c54a36c52fb5aaed35220d93edf4982dc3b250e4ba91c")
    # Take only Luke's Komodo table and provenance from 59328a18. Keep the
    # pinned kernel's other boards, IRQ, trigger and DMA operations intact.
    table = modes[modes.index("/*\n * KM4 1344x2992"):modes.index("/* The modes of one panel;")]
    source = replace_one(base, "struct gs_decon_soc_data {", table + "struct gs_decon_soc_data {")
    source = replace_one(source, "dc->soc = device_get_match_data(dev);", """dc->soc = device_get_match_data(dev);
	if (of_machine_is_compatible("google,zumapro-komodo") &&
	    (stage != GS_DECON_STAGE_MEASURE || dc->soc != &zumapro_decon_data))
		return dev_err_probe(dev, -ENODEV, "Komodo requires gs_decon.stage=1\\n");""")
    source = replace_one(source, "u32 source_width, source_height;", """u32 source_width, source_height;
	const struct drm_display_mode *boot = &dc->soc->modes[0];

	if (of_machine_is_compatible("google,zumapro-komodo")) {
		boot = &komodo_decon_modes[0];
		if (dc->boot_fb.start != 0xfac00000 ||
		    resource_size(&dc->boot_fb) != boot->hdisplay * boot->vdisplay * 4 ||
		    FIELD_GET(IDMA_IMG_FORMAT, readl(dc->dma + RDMA_IN_CTRL_0)) >
			    IDMA_IMG_FORMAT_LAST_8888)
			return -ENODEV;
	}""")
    for field in ("hdisplay", "vdisplay"):
        source = replace_one(source, f"dc->soc->modes[0].{field}", f"boot->{field}")

    def writes(text):
        return [line for line in text.splitlines() if "writel(" in line]

    if writes(base) != writes(source):
        raise SystemExit("Unexpected change to DECON writes")
    # Clang overlays only this translation unit. Nothing in the source
    # directory or any other build is changed.
    target = out / "gs-decon-stage1.c"
    target.write_text(source)
    overlay = {"version": 0, "use-external-names": False, "roots": [
        {"type": "file", "name": str(driver), "external-contents": str(target)}
    ]}
    (out / "display.json").write_text(json.dumps(overlay) + "\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: display.py LINUX_SOURCE BUILD_DIRECTORY")
    prepare(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
