// SPDX-License-Identifier: GPL-2.0-only
// Host tests only. Echo the input bytes and require exactly one free per result.
#include "../../mm_chat.h"
#include <stdlib.h>
#include <string.h>
static char *pending;
static char *sent;
#ifdef MM_VOICE
int32_t mm_voice_version(void) { return 1; }
#endif
int32_t mm_command(const char *json) {
    if (pending || sent) abort();
    pending = strdup(json);
    return pending == NULL;
}
int32_t mm_start(const char *json) { return mm_command(json); }
char *mm_poll(void) {
    if (sent) abort();
    sent = pending;
    pending = NULL;
    return sent;
}
void mm_free(char *event) {
    if (!sent || event != sent) abort();
    free(sent);
    sent = NULL;
}
void mm_stop(void) { if (pending || sent) abort(); }
