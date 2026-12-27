/* SPDX-License-Identifier: GPL-2.0-only */
/* Host-only adapter. Record a mapper request, never map or access memory. */
typedef uint64_t u64;
enum request { NONE, MEMREMAP_WC, MEMREMAP_WB };
static enum request pending;

static void *memremap(unsigned long token, u32 size, enum request how)
{
	assert(token == (uintptr_t)&pending && size && pending == NONE);
	pending = how;
	return &pending;
}

static void memunmap(void *token)
{
	assert(token == &pending && pending != NONE);
	pending = NONE;
}

#define MAX_CP_NUM 1
#define __iomem
#define __force
#define mif_err(...) ((void)0)
#define EXPORT_SYMBOL(name)
#include "mapping.inc"

static u32 cell(struct device_node n, const char *name)
{
	u32 value;

	assert(of_property_count_u32_elems(&n, name) == 1);
	assert(!of_property_read_u32(&n, name, &value));
	return value;
}

static void check_mappers(enum request expected)
{
	static const char * const prefixes[] = {
		"pktproc_dl_info", "pktproc_dl_desc", "pktproc_dl_buff",
		"pktproc_ul_info", "pktproc_ul_desc", "pktproc_ul_buff",
	};
	struct device_node cp = node("/cpif");
	struct device_node ipc = node("/cp-shmem/regions/ipc");
	struct cp_shared_mem *shm = &_cp_shmem[0][SHMEM_IPC];
	unsigned int i;

	assert(cell(ipc, "region,index") == SHMEM_IPC);
	shm->size = cell(ipc, "region,size");
	shm->cached = cell(ipc, "region,cached");
	shm->p_base = (uintptr_t)&pending;
	assert(cp_shmem_get_region(0, SHMEM_IPC) == &pending);
	/* Reusing a mapping should not make a second request. */
	assert(cp_shmem_get_region(0, SHMEM_IPC) == &pending && pending == expected);
	cp_shmem_release_region(0, SHMEM_IPC);
	assert(pending == NONE && !shm->v_base);

	for (i = 0; i < ARRAY_SIZE(prefixes); i++) {
		struct device_node bank = node(i < 3 ? "/cp-shmem/regions/pktproc" :
						       "/cp-shmem/regions/pktproc-ul");
		u32 start = cell(bank, "region,offset");
		u32 capacity = cell(bank, "region,size");
		char name[64];
		u32 offset, size, cached;
		void *result;

		snprintf(name, sizeof(name), "%s_rgn_offset", prefixes[i]);
		offset = cell(cp, name);
		snprintf(name, sizeof(name), "%s_rgn_size", prefixes[i]);
		size = cell(cp, name);
		snprintf(name, sizeof(name), "%s_rgn_cached", prefixes[i]);
		cached = cell(cp, name);
		assert(offset >= start && pktproc_rgn_ok(offset - start, size, capacity));
		assert(!pktproc_rgn_ok(offset - start, size, offset - start + size - 1));
		result = pktproc_map_rgn((uintptr_t)&pending, size, cached);
		assert(result == &pending && pending == expected);
		pktproc_unmap_rgn(result);
		assert(pending == NONE);
	}
}
