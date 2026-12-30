// SPDX-License-Identifier: GPL-2.0-only
#include "entry.h"
#include <errno.h>
#include <unistd.h>

static void wipe(void *memory, size_t count)
{
    volatile unsigned char *p = memory;
    while (count--)
        *p++ = 0;
}

void clear_entry(struct entry *state)
{
    wipe(state, sizeof(*state));
}

struct view public_view(const struct entry *state)
{
    return (struct view){state->phase, state->used, state->mismatch};
}

enum result press(struct entry *state, unsigned action, int output)
{
    if (action == CANCEL) {
        clear_entry(state);
        return STOPPED;
    }
    if (state->phase == INTRO) {
        if (action == NEXT)
            state->phase = CHOOSE;
        return EDITING;
    }
    char *digits = state->phase == CHOOSE ? state->first : state->repeat;
    if (action < 10 && state->used < MAX_DIGITS) {
        state->mismatch = false;
        digits[state->used++] = (char)('0' + action);
    } else if (action == ERASE && state->used) {
        digits[--state->used] = 0;
    } else if (action == RESET) {
        clear_entry(state);
        state->phase = CHOOSE;
    } else if (action == NEXT && state->used >= MIN_DIGITS) {
        if (state->phase == CHOOSE) {
            state->first_len = state->used;
            state->used = 0;
            state->phase = REPEAT;
            return EDITING;
        }
        unsigned difference = state->used ^ state->first_len;
        for (unsigned i = 0; i < MAX_DIGITS; i++)
            difference |= (unsigned)(state->first[i] ^ state->repeat[i]);
        if (difference) {
            clear_entry(state);
            state->phase = CHOOSE;
            state->mismatch = true;
            return EDITING;
        }
        /* One bounded write, only after a second explicit submit. */
        state->first[state->used] = '\n';
        ssize_t size = state->used + 1;
        ssize_t sent = write(output, state->first, (size_t)size);
        clear_entry(state);
        return sent == size ? SUBMITTED : FAILED;
    }
    return EDITING;
}

#ifndef AKITA_FIRST_BOOT
/* Demo receiver only. Call after the child exited successfully, on a
 * nonblocking pipe. Fail closed on a retained writer or trailing data. */
bool discard_frame(int fd)
{
    unsigned char frame[MAX_DIGITS + 2] = {0};
    size_t used = 0;
    bool valid = false;
    while (used < sizeof(frame)) {
        ssize_t n = read(fd, frame + used, sizeof(frame) - used);
        if (n < 0) {
            if (errno == EINTR)
                continue;
            break;
        }
        if (n == 0) {
            valid = used >= MIN_DIGITS + 1 && frame[used - 1] == '\n';
            for (size_t i = 0; i + 1 < used; i++)
                valid &= frame[i] >= '0' && frame[i] <= '9';
            break;
        }
        used += (size_t)n;
    }
    wipe(frame, sizeof(frame));
    return valid;
}
#endif
