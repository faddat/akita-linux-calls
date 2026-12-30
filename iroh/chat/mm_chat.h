/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MM_CHAT_H
#define MM_CHAT_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
int32_t mm_start(const char *json);
int32_t mm_command(const char *json);
char *mm_poll(void);
void mm_free(char *event);
void mm_stop(void);
#ifdef __cplusplus
}
#endif
#endif
