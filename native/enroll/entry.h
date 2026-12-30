// SPDX-License-Identifier: GPL-2.0-only
#ifndef AKITA_ENTRY_H
#define AKITA_ENTRY_H

#include <stdbool.h>
#include <stddef.h>

enum { MIN_DIGITS = 8, MAX_DIGITS = 12 };
enum phase { INTRO, CHOOSE, REPEAT };
/* Digits 0 through 9 are their own actions. */
enum action { NONE = 10, CANCEL, RESET, ERASE, NEXT };
enum result { EDITING, STOPPED, SUBMITTED, FAILED };

struct entry {
    char first[MAX_DIGITS + 1];
    char repeat[MAX_DIGITS];
    unsigned first_len, used;
    enum phase phase;
    bool mismatch;
};

/* This is the entire renderer interface. No PIN bytes cross it. */
struct view {
    enum phase phase;
    unsigned used;
    bool mismatch;
};

void clear_entry(struct entry *state);
struct view public_view(const struct entry *state);
enum result press(struct entry *state, unsigned action, int output);
#ifndef AKITA_FIRST_BOOT
bool discard_frame(int fd);
#endif

#endif
