// SPDX-License-Identifier: GPL-2.0-only
/* Offline userspace harness for the pinned AoC card driver. */
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "dt-bindings/sound/google,aoc.h"
#include "google-aoc-enum.h"

typedef uint32_t u32;
struct device;
struct snd_soc_pcm_runtime;
struct snd_soc_dai_link {
	u32 id;
	int *codecs;
	int (*init)(struct snd_soc_pcm_runtime *);
};
struct snd_soc_card {
	struct snd_soc_dai_link *dai_link;
	unsigned int num_links;
};
struct snd_soc_pcm_runtime {
	struct snd_soc_dai_link *dai_link;
	unsigned int id;
};
static int null_component;

#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define devm_kcalloc(dev, n, size, flags) calloc(n, size)
#define kcalloc(n, size, flags) calloc(n, size)
#define kfree free
#define of_device_is_compatible(node, value) (!strcmp(node, value))
#define mutex_unlock(lock) ((void)0)
#define pr_err(...) ((void)0)
/* The pinned ALSA Makefile defines GS201 even for the zuma build. */
#define CONFIG_SOC_GS201 1
#define IS_ENABLED(option) option
#include "driver.inc"

#define AKITA "google,akita-aoc-sound"

/* The standard PCM order must still work without a callback. */
static void check_normal_order(void)
{
	struct snd_soc_dai_link links[UC_AUDIO_RECORD + 1] = {};
	struct snd_soc_card card = { links, ARRAY_SIZE(links) };
	struct snd_soc_pcm_runtime fe;

	for (unsigned int i = 0; i < card.num_links; i++) {
		links[i].id = aoc_fe_links[card.num_links - i - 1].port;
		links[i].codecs = &null_component;
	}
	assert(aoc_sort_dai_links(NULL, &card) == 0);
	apply_fix(&card, AKITA);
	for (unsigned int i = 0; i < card.num_links; i++)
		assert(!card.dai_link[i].init);
	fe = (struct snd_soc_pcm_runtime){
		.dai_link = &card.dai_link[UC_AUDIO_RECORD], .id = UC_AUDIO_RECORD
	};
	assert(fe.dai_link->id == AOC_PORT_EP1_CAPTURE);
	assert(check_open(&fe, fe.id) == 0);
	free(card.dai_link);
}

int main(void)
{
	struct snd_soc_dai_link links[] = {
		{ .id = INTERNAL_MIC_TX, .codecs = &null_component },
		{ .id = IDX_EP1_TX, .codecs = &null_component },
	};
	struct snd_soc_card card = { links, ARRAY_SIZE(links) };
	struct snd_soc_pcm_runtime fe;

	assert(UC_AUDIO_RECORD == 8);
	assert(aoc_fe_index(IDX_EP1_TX) == UC_AUDIO_RECORD);
	check_normal_order();
	assert(ARRAY_SIZE(audio_service_names) - 1 == 32);
	assert(aoc_sort_dai_links(NULL, &card) == 0);
	assert(card.dai_link[0].id == AOC_PORT_EP1_CAPTURE);
	assert(card.dai_link[1].id == AOC_PORT_INTERNAL_MIC_TX);
	/* ASoC uses card->num_rtd++ starting at zero, then calls link init
	 * before soc_new_pcm(). No PCM or other device is opened here. */
	fe = (struct snd_soc_pcm_runtime){ .dai_link = &card.dai_link[0] };
	assert(check_open(&fe, fe.id) == -EINVAL);

	apply_fix(&card, "google,husky-aoc-sound");
	assert(!fe.dai_link->init);
	card.dai_link[1].codecs = NULL;
	apply_fix(&card, AKITA);
	assert(!fe.dai_link->init);
	card.dai_link[1].codecs = &null_component;
	card.dai_link[1].id = AOC_PORT_TDM_0_TX;
	apply_fix(&card, AKITA);
	assert(!fe.dai_link->init);
	card.dai_link[1].id = AOC_PORT_INTERNAL_MIC_TX;
	card.num_links = 1;
	apply_fix(&card, AKITA);
	assert(!fe.dai_link->init);
	card.num_links = 2;
	apply_fix(&card, AKITA);
	assert(fe.dai_link->init && !card.dai_link[1].init);
	assert(fe.dai_link->init(&fe) == 0);
	assert(fe.id == UC_AUDIO_RECORD && fe.dai_link->id == IDX_EP1_TX);
	assert(check_open(&fe, fe.id) == 0);
	assert(check_open(&fe, fe.id + 1) == -EINVAL);
	free(card.dai_link);
	puts("EP1 number guard: PCM 0 rejected, PCM 8 accepted, PCM 9 rejected.");
	puts("AoC service table: 32 names required for this kernel configuration.");
	return 0;
}
