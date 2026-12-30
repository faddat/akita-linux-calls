/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MM_CHAT_H
#define MM_CHAT_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
int32_t mm_start(const char *json);
#ifdef MM_VOICE
/* Voice-enabled archives only. Check for version 1 before starting. */
int32_t mm_voice_version(void);
#endif
int32_t mm_command(const char *json);
char *mm_poll(void);
#ifdef __APPLE__
/* Single QR in packed 8-bit grayscale. Free a non-NULL result with mm_free. */
char *mm_qr_decode(const uint8_t *pixels, uint32_t count, uint32_t width, uint32_t height);
#endif
void mm_free(char *event);
void mm_stop(void);
#ifdef __cplusplus
}
#endif
#endif
