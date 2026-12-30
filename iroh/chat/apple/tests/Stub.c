// SPDX-License-Identifier: GPL-2.0-only
// Offline builds never load Rust or open any sockets.
#include "../../mm_chat.h"
#include <stdlib.h>
#include <string.h>
#ifdef MM_VOICE
int32_t mm_voice_version(void) { return 1; }
#endif

static int consume;
/* Fail the offline test if it accidentally uses a real detector path. */
char *mm_qr_decode(const uint8_t *pixels, uint32_t count, uint32_t width, uint32_t height) {
    abort();
}
int32_t mm_start(const char *json) { return strstr(json, "\"start\"") ? 0 : 1; }
int32_t mm_command(const char *json) { return strstr(json, "\"send\"") ? 0 : 1; }
char *mm_poll(void) {
    if (consume == 0) {
        consume = 1;
        return strdup("{\"type\":\"delivered\",\"tag\":1,\"future\":3}");
    }
    if (consume != 2) abort();
    return NULL;
}
void mm_free(char *event) { if (consume++ != 1) abort(); free(event); }
void mm_stop(void) { if (consume != 2) abort(); }
