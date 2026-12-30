// SPDX-License-Identifier: GPL-2.0-only
/* Offline test harness. All candidate values are generated for this run. */
#include "entry.h"
#include "session.h"
#include <assert.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static unsigned fake[MAX_DIGITS];

static void type(struct entry *state, unsigned n, int output)
{
    for (unsigned i = 0; i < n; i++)
        assert(press(state, fake[i], output) == EDITING);
}

static void verify_erased(struct entry *state)
{
    const struct entry blank = {0};
    assert(!memcmp(state, &blank, sizeof(*state)));
}

static void matched(unsigned size)
{
    int p[2];
    assert(pipe(p) == 0);
    struct entry state = {0};
    type(&state, 2, p[1]);
    assert(!state.used && state.phase == INTRO);
    assert(press(&state, NEXT, p[1]) == EDITING);
    type(&state, MIN_DIGITS - 1, p[1]);
    assert(press(&state, NEXT, p[1]) == EDITING && state.phase == CHOOSE);
    assert(press(&state, RESET, p[1]) == EDITING && !state.used);
    type(&state, size, p[1]);
    if (size == MAX_DIGITS) {
        assert(press(&state, (fake[0] + 1) % 10, p[1]) == EDITING);
        assert(state.used == MAX_DIGITS);
    }
    assert(press(&state, ERASE, p[1]) == EDITING && state.first[size - 1] == 0);
    assert(press(&state, fake[size - 1], p[1]) == EDITING);
    assert(press(&state, NEXT, p[1]) == EDITING && state.phase == REPEAT && !state.used);
    type(&state, size, p[1]);
    assert(press(&state, NEXT, p[1]) == SUBMITTED);
    verify_erased(&state);
    close(p[1]);
    char buf[MAX_DIGITS + 2];
    assert(read(p[0], buf, sizeof(buf)) == (ssize_t)size + 1);
    for (unsigned i = 0; i < size; i++)
        assert(buf[i] == '0' + (char)fake[i]);
    assert(buf[size] == '\n' && read(p[0], buf, sizeof(buf)) == 0);
    close(p[0]);
}

static void mismatch_and_cancel(void)
{
    int p[2];
    assert(pipe(p) == 0);
    for (int trial = 0; trial < 2; trial++) {
        struct entry state = {.phase = CHOOSE};
        type(&state, MAX_DIGITS, p[1]);
        assert(press(&state, NEXT, p[1]) == EDITING);
        type(&state, MAX_DIGITS - 1, p[1]);
        if (trial)
            assert(press(&state, (fake[MAX_DIGITS-1] + 1) % 10, p[1]) == EDITING);
        assert(press(&state, NEXT, p[1]) == EDITING);
        assert(state.phase == CHOOSE && state.mismatch && !state.used && !state.first_len);
        for (unsigned i = 0; i < MAX_DIGITS; i++)
            assert(!state.first[i] && !state.repeat[i]);
    }
    for (int phase = INTRO; phase <= REPEAT; phase++) {
        struct entry state = {0};
        for (int step = 0; step < phase; step++) {
            assert(press(&state, NEXT, p[1]) == EDITING);
            type(&state, MIN_DIGITS, p[1]);
        }
        assert(press(&state, CANCEL, p[1]) == STOPPED);
        verify_erased(&state);
    }
    close(p[1]);
    char dummy;
    assert(read(p[0], &dummy, 1) == 0);
    close(p[0]);
}

static int attempt(int fd)
{
    struct entry state = {.phase = CHOOSE};
    type(&state, MAX_DIGITS, fd);
    assert(press(&state, NEXT, fd) == EDITING);
    type(&state, MAX_DIGITS, fd);
    enum result outcome = press(&state, NEXT, fd);
    verify_erased(&state);
    return outcome == SUBMITTED ? CONFIRMED : ERROR_EXIT;
}

static int cancel(int fd)
{
    struct entry state = {.phase = CHOOSE};
    type(&state, MIN_DIGITS, fd);
    return press(&state, CANCEL, fd) == STOPPED ? CANCELLED : ERROR_EXIT;
}

static int failed_after_submit(int fd)
{
    assert(attempt(fd) == CONFIRMED);
    return ERROR_EXIT;
}

static int extra_frame(int fd)
{
    assert(attempt(fd) == CONFIRMED);
    return attempt(fd);
}

static bool receive(char *frame, size_t size, bool leave_open)
{
    int p[2];
    assert(pipe(p) == 0);
    assert(fcntl(p[0], F_SETFL, O_NONBLOCK) == 0);
    assert(write(p[1], frame, size) == (ssize_t)size);
    if (!leave_open)
        close(p[1]);
    bool result = discard_frame(p[0]);
    if (leave_open)
        close(p[1]);
    close(p[0]);
    return result;
}

int main(void)
{
    srand((unsigned)time(NULL) ^ (unsigned)getpid());
    char frame[MAX_DIGITS + 2];
    for (unsigned i = 0; i < MAX_DIGITS; i++) {
        fake[i] = (unsigned)rand() % 10;
        frame[i] = (char)('0' + fake[i]);
    }
    for (unsigned i = MIN_DIGITS; i <= MAX_DIGITS; i++)
        matched(i);
    mismatch_and_cancel();
    assert(attempt(-1) == ERROR_EXIT);
    assert(run_demo(attempt) == CONFIRMED);
    assert(run_demo(cancel) == CANCELLED);
    assert(run_demo(failed_after_submit) == ERROR_EXIT);
    assert(run_demo(extra_frame) == ERROR_EXIT);
    frame[MAX_DIGITS] = '\n';
    frame[MAX_DIGITS + 1] = '\n';
    assert(receive(frame, MAX_DIGITS + 1, false));
    assert(!receive(frame, MAX_DIGITS + 1, true));
    assert(!receive(frame, MAX_DIGITS + 2, false));
    assert(!receive(frame, MAX_DIGITS, false));
    assert(!receive(frame, 0, false));
    frame[MIN_DIGITS] = '\n';
    assert(receive(frame, MIN_DIGITS + 1, false));
    frame[MIN_DIGITS - 1] = '\n';
    assert(!receive(frame, MIN_DIGITS, false));
    assert(!receive(frame, MIN_DIGITS + 1, false));
    frame[0] = '\0';
    assert(!receive(frame, MAX_DIGITS + 1, false));
    return 0;
}
