/* SPDX-License-Identifier: GPL-2.0-only */
/* Userspace fixture only. No kernel compilation includes this directory. */
#ifndef AKITA_FIXTURE_OF_H
#define AKITA_FIXTURE_OF_H

#include <libfdt.h>
#include <stdint.h>
#include <stdbool.h>

typedef uint32_t u32;
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define __free(type) /* libfdt offsets carry no references */
struct device_node {
	int offset;
};
static void *blob;

static bool of_machine_is_compatible(const char *name)
{
	return !fdt_node_check_compatible(blob, 0, name);
}

static bool of_device_is_compatible(const struct device_node *node, const char *name)
{
	return !fdt_node_check_compatible(blob, node->offset, name);
}

static int of_property_count_u32_elems(const struct device_node *node, const char *name)
{
	int len;

	if (!fdt_getprop(blob, node->offset, name, &len) || len % 4)
		return -1;
	return len / 4;
}

static int of_property_read_u32(const struct device_node *node, const char *name, u32 *out)
{
	int len;
	const fdt32_t *p = fdt_getprop(blob, node->offset, name, &len);

	if (!p || len < 4)
		return -1;
	*out = fdt32_to_cpu(*p);
	return 0;
}

static struct device_node *of_get_child_by_name(const struct device_node *node, const char *name)
{
	static struct device_node child;

	child.offset = fdt_subnode_offset(blob, node->offset, name);
	return child.offset < 0 ? NULL : &child;
}

#define for_each_child_of_node_scoped(parent, child) \
	for (struct device_node it = { fdt_first_subnode(blob, (parent)->offset) }, \
	     *child = &it; it.offset >= 0; it.offset = fdt_next_subnode(blob, it.offset))
#endif
