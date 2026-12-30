// SPDX-License-Identifier: GPL-2.0-only
// Test the production receiver without changing IDs, launching GTK or using real input.
#define main supervisor_main
#include "supervisor.c"
#undef main
#undef NDEBUG
#include <assert.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static unsigned char sample[MAX_DIGITS + 2];

#ifdef __linux__
enum scenario {
    MATCH, CANCEL_CLEAN, EMPTY_SUCCESS, CANCEL_AFTER, FAILED_AFTER, DOUBLE, EMPTY_EXTRA,
    EMPTY_CANCEL, TRUNCATED, BAD_DIGIT, BAD_END, SHORT, FOREIGN_PID, WRONG_UID, WRONG_GID,
    NO_CREDS, RETAINED, HUNG, BROKEN_OUTPUT
};

static void emit(int fd, size_t n)
{
    assert(send(fd, sample, n, MSG_NOSIGNAL) == (ssize_t)n);
}

static void exercise(enum scenario which, size_t n)
{
    int pair[2], out[2];
    assert(channel(pair));
    assert(!output_pipe(pair[1], getuid()));
    assert(pipe(out) == 0);
    assert(!output_pipe(out[0], getuid()));
    assert(!output_pipe(out[1], getuid() + 1));
    assert(output_pipe(out[1], getuid()));
    if (which == NO_CREDS) {
        int off = 0;
        assert(setsockopt(pair[0], SOL_SOCKET, SO_PASSCRED, &off, sizeof(off)) == 0);
    }
    if (which == FOREIGN_PID)
        emit(pair[1], n);
    pid_t child = fork();
    assert(child >= 0);
    if (!child) {
        close(pair[0]);
        close(out[0]);
        close(out[1]);
        if (which == HUNG)
            for (;;) pause();
        if (which == EMPTY_CANCEL)
            emit(pair[1], 0);
        if (which == CANCEL_CLEAN || which == EMPTY_CANCEL)
            _exit(CANCELLED);
        if (which == FOREIGN_PID || which == EMPTY_SUCCESS)
            _exit(CONFIRMED);
        if (which == BAD_DIGIT)
            sample[2] = 0;
        if (which == BAD_END)
            sample[n - 1] = ' ';
        if (which == SHORT) {
            n = MIN_DIGITS;
            sample[n - 1] = '\n';
        }
        if (which == TRUNCATED)
            sample[n++] = '\n';
        emit(pair[1], n);
        if (which == DOUBLE)
            emit(pair[1], n);
        if (which == EMPTY_EXTRA)
            emit(pair[1], 0);
        _exit(which == FAILED_AFTER ? ERROR_EXIT : which == CANCEL_AFTER ? CANCELLED : CONFIRMED);
    }
    if (which != RETAINED)
        close(pair[1]);
    if (which == BROKEN_OUTPUT)
        close(out[0]);
    int result = supervise(pair[0], child, getuid() + (which == WRONG_UID),
                           getgid() + (which == WRONG_GID), out[1], which == HUNG ? 30 : 3000);
    close(out[1]);
    close(pair[0]);
    if (which == RETAINED)
        close(pair[1]);
    int expected = which == MATCH ? CONFIRMED : which == CANCEL_CLEAN ? CANCELLED : ERROR_EXIT;
    assert(result == expected);
    assert(waitpid(child, NULL, WNOHANG) == -1 && errno == ECHILD);
    if (which != BROKEN_OUTPUT) {
        unsigned char received[MAX_DIGITS + 2];
        ssize_t bytes = read(out[0], received, sizeof(received));
        if (which == MATCH)
            assert(bytes == (ssize_t)n && !memcmp(received, sample, n));
        else
            assert(bytes == 0);
        assert(read(out[0], received, 1) == 0);
        close(out[0]);
    }
}
#endif

int main(void)
{
    if (!getuid() || !geteuid())
        return 77;
    srand((unsigned)time(NULL) ^ (unsigned)getpid());
    for (size_t len = MIN_DIGITS; len <= MAX_DIGITS; len++) {
        for (size_t i = 0; i < len; i++)
            sample[i] = '0' + rand() % 10;
        sample[len] = '\n';
        assert(valid_frame(sample, (ssize_t)len + 1));
#ifdef __linux__
        exercise(MATCH, len + 1);
#endif
    }
    assert(!valid_frame(sample, -1) && !valid_frame(sample, 0));
    assert(!valid_frame(sample, MIN_DIGITS) && !valid_frame(sample, MAX_DIGITS + 2));
#ifdef __linux__
    assert(signal(SIGPIPE, SIG_IGN) != SIG_ERR);
    for (int which = CANCEL_CLEAN; which <= BROKEN_OUTPUT; which++)
        exercise(which, MAX_DIGITS + 1);
#endif
    sample[0] = '\n';
    assert(!valid_frame(sample, MAX_DIGITS + 1));
    return 0;
}
