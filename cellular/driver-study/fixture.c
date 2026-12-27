// SPDX-License-Identifier: GPL-2.0-only
/* Exercise driver helpers via libfdt and recording stubs. No driver entry points. */
#include <assert.h>
#include <stdio.h>
#include "include/linux/soc/google/akita-cp-match-study.h"
#include "drivers/soc/google/cpif/akita-memory-study.h"

static struct device_node node(const char *path)
{
	struct device_node n = { fdt_path_offset(blob, path) };

	assert(n.offset >= 0);
	return n;
}

static void load(const char *file)
{
	FILE *f = fopen(file, "rb");
	long size;

	assert(f && !fseek(f, 0, SEEK_END));
	size = ftell(f);
	assert(size > 0 && size < (1 << 20));
	rewind(f);
	blob = malloc(size);
	assert(blob && fread(blob, 1, size, f) == (size_t)size);
	assert(!fclose(f));
	assert(!fdt_check_full(blob, size));
}

static void check_matches(void)
{
	struct device_node host = node("/soc@0/pcie@12100000");
	struct device_node phy = node("/soc@0/phy@12140000");
	struct device_node wifi = node("/soc@0/phy@13160000");

	assert(akita_reject_cp_fallback(&host));
	assert(akita_reject_cp_fallback(&phy));
	assert(!akita_reject_cp_fallback(&wifi));
}

#include "mapping-test.h"

/* Fault injection mutates a heap copy of the already-disabled candidate. */
static void exercise_memory(void)
{
	static const char * const flags[] = {
		"legacy_raw_rx_buffer_cached",
		"pktproc_dl_use_hw_iocc", "pktproc_ul_use_hw_iocc",
		"pktproc_dl_info_rgn_cached", "pktproc_dl_desc_rgn_cached",
		"pktproc_dl_buff_rgn_cached", "pktproc_ul_info_rgn_cached",
		"pktproc_ul_desc_rgn_cached", "pktproc_ul_buff_rgn_cached",
	};
	struct device_node cp = node("/cpif");
	struct device_node shm = node("/cp-shmem");
	struct device_node ipc = node("/cp-shmem/regions/ipc");
	struct device_node msi = node("/cp-shmem/regions/msi");
	unsigned int i;

	assert(akita_packet_wc(&cp) && akita_ipc_wc(&shm));
	for (i = 0; i < ARRAY_SIZE(flags); i++) {
		assert(!fdt_setprop_inplace_u32(blob, cp.offset, flags[i], 1));
		assert(!akita_packet_wc(&cp));
		assert(!fdt_setprop_inplace_u32(blob, cp.offset, flags[i], 0));
	}
	assert(!fdt_setprop_inplace_u32(blob, ipc.offset, "region,cached", 1));
	assert(!akita_ipc_wc(&shm));
	assert(!fdt_setprop_inplace_u32(blob, ipc.offset, "region,cached", 0));
	assert(!fdt_setprop_inplace_u32(blob, msi.offset, "region,index", SHMEM_IPC));
	assert(!akita_ipc_wc(&shm));
	assert(!fdt_setprop_inplace_u32(blob, msi.offset, "region,index", SHMEM_MSI));
	assert(akita_ipc_wc(&shm));
	assert(!fdt_setprop_inplace_u32(blob, cp.offset, "pktproc_dl_support", 0));
	assert(!akita_packet_wc(&cp));
	assert(!fdt_setprop_inplace_u32(blob, cp.offset, "pktproc_dl_support", 1));
	assert(!fdt_setprop_inplace_u32(blob, shm.offset, "use_mem_map_on_cp", 1));
	assert(!akita_ipc_wc(&shm));
	assert(!fdt_setprop_inplace_u32(blob, shm.offset, "use_mem_map_on_cp", 0));
	assert(akita_packet_wc(&cp) && akita_ipc_wc(&shm));
	assert(!fdt_nop_property(blob, ipc.offset, "region,cached"));
	assert(!akita_ipc_wc(&shm));
	assert(!fdt_nop_property(blob, cp.offset, "pktproc_ul_use_hw_iocc"));
	assert(!akita_packet_wc(&cp));
}

int main(int argc, char **argv)
{
	struct device_node cp, shm, host, phy;

	assert(argc == 3);
	load(argv[1]);
	check_matches();
	check_mappers(MEMREMAP_WB);
	cp = node("/cpif");
	shm = node("/cp-shmem");
	assert(!akita_packet_wc(&cp) && !akita_ipc_wc(&shm));
	/* The study's scope is identified by the Akita root compatible. */
	host = node("/soc@0/pcie@12100000");
	phy = node("/soc@0/phy@12140000");
	assert(!fdt_nop_property(blob, 0, "compatible"));
	assert(!akita_reject_cp_fallback(&host));
	assert(!akita_reject_cp_fallback(&phy));
	free(blob);
	load(argv[2]);
	check_matches();
	check_mappers(MEMREMAP_WC);
	exercise_memory();
	free(blob);
	puts("PASS  Pinned packet and IPC helpers requested WB then WC for seven regions.");
	puts("PASS  Driver predicates rejected both fallbacks, preserved Wi-Fi and checked memory.");
	return 0;
}
