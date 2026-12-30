// SPDX-License-Identifier: GPL-2.0-only
/* Local fixtures only. Never start GTK, inspect a real session or change IDs. */
#define _GNU_SOURCE
#include "entry.h"
#include "session.h"
#include <assert.h>
#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

static unsigned fake[MAX_DIGITS];

static int unexpected_ui(int output)
{
    (void)output;
    abort();
}

/* No inherited endpoint, a pipe, a stream, and a socket created by this
 * process rather than a root parent must all fail before asking for input. */
static void reject(int fd)
{
    assert(dup2(fd, 3) == 3);
    assert(run_client(unexpected_ui) == ERROR_EXIT);
    if (fd != 3)
        close(fd);
    close(3);
}

static void empty(int fd)
{
    char byte;
    assert(recv(fd, &byte, 1, MSG_DONTWAIT) == -1);
    assert(errno == EAGAIN || errno == EWOULDBLOCK);
}

static void submit(unsigned len)
{
    int pair[2];
#ifdef __linux__
    int enabled = 1;
    assert(socketpair(AF_UNIX, SOCK_SEQPACKET, 0, pair) == 0);
    assert(setsockopt(pair[0], SOL_SOCKET, SO_PASSCRED, &enabled, sizeof(enabled)) == 0);
#else
    /* macOS has no local seqpacket support. Check packet boundaries only.
     * The production client always rejects non-Linux platforms. */
    assert(socketpair(AF_UNIX, SOCK_DGRAM, 0, pair) == 0);
#endif
    struct entry state = {0};
    assert(press(&state, NEXT, pair[1]) == EDITING);
    for (unsigned attempt = 0; attempt < 2; attempt++) {
        for (unsigned i = 0; i < len; i++)
            assert(press(&state, fake[i], pair[1]) == EDITING);
        assert(press(&state, NEXT, pair[1]) == EDITING);
        for (unsigned i = 0; i < len; i++) {
            unsigned digit = fake[i];
            if (attempt == 0 && i == 0)
                digit = (digit + 1) % 10;
            assert(press(&state, digit, pair[1]) == EDITING);
        }
        empty(pair[0]);
        if (attempt == 0) {
            assert(press(&state, NEXT, pair[1]) == EDITING);
            assert(state.mismatch && state.phase == CHOOSE);
            empty(pair[0]);
        }
    }
    assert(press(&state, NEXT, pair[1]) == SUBMITTED);
    struct entry blank = {0};
    assert(!memcmp(&blank, &state, sizeof(state)));

    char frame[MAX_DIGITS + 2] = {0};
    struct iovec iov = {.iov_base = frame, .iov_len = sizeof(frame)};
    struct msghdr message = {.msg_iov = &iov, .msg_iovlen = 1};
#ifdef __linux__
    union { struct cmsghdr align; char bytes[CMSG_SPACE(sizeof(struct ucred))]; } ancillary;
    message.msg_control = ancillary.bytes;
    message.msg_controllen = sizeof(ancillary.bytes);
#endif
    assert(recvmsg(pair[0], &message, MSG_DONTWAIT) == (ssize_t)len + 1);
    assert(!(message.msg_flags & (MSG_TRUNC | MSG_CTRUNC)));
#ifdef __linux__
    struct cmsghdr *c = CMSG_FIRSTHDR(&message);
    assert(c && c->cmsg_level == SOL_SOCKET && c->cmsg_type == SCM_CREDENTIALS);
    struct ucred peer;
    assert(c->cmsg_len == CMSG_LEN(sizeof(peer)));
    memcpy(&peer, CMSG_DATA(c), sizeof(peer));
    assert(peer.pid == getpid() && peer.uid == getuid() && peer.gid == getgid());
    assert(!CMSG_NXTHDR(&message, c));
#endif
    for (unsigned i = 0; i < len; i++)
        assert(frame[i] == '0' + (int)fake[i]);
    assert(frame[len] == '\n');
    empty(pair[0]);
    for (int step = INTRO; step <= REPEAT; step++) {
        for (int i = INTRO; i < step; i++) {
            assert(press(&state, NEXT, pair[1]) == EDITING);
            for (unsigned j = 0; j < len; j++)
                assert(press(&state, fake[j], pair[1]) == EDITING);
        }
        assert(press(&state, CANCEL, pair[1]) == STOPPED);
        assert(!memcmp(&blank, &state, sizeof(state)));
        empty(pair[0]);
    }
    close(pair[0]);
    reject(pair[1]);
}

int main(void)
{
    close(3);
    assert(run_client(unexpected_ui) == ERROR_EXIT);
    int pair[2];
    assert(pipe(pair) == 0);
    close(pair[0]);
    reject(pair[1]);
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    close(pair[0]);
    reject(pair[1]);
    srand((unsigned)time(NULL) ^ (unsigned)getpid());
    for (unsigned i = 0; i < MAX_DIGITS; i++)
        fake[i] = (unsigned)rand() % 10;
    for (unsigned size = MIN_DIGITS; size <= MAX_DIGITS; size++)
        submit(size);
    return 0;
}
