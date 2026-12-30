// SPDX-License-Identifier: GPL-2.0-only
#ifndef AKITA_SESSION_H
#define AKITA_SESSION_H

enum { CONFIRMED = 0, ERROR_EXIT = 1, CANCELLED = 2 };
#ifdef AKITA_FIRST_BOOT
int run_client(int (*ui)(int));
#else
int run_demo(int (*ui)(int));
#endif
int touch_ui(int output);

#endif
