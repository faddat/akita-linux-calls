// SPDX-License-Identifier: GPL-2.0-only
// The compact boot launcher owns the trusted seat and the account transition.
#define _GNU_SOURCE
#include "entry.h"
#include "session.h"
#include <stddef.h>
#include <unistd.h>

static bool valid_frame(const unsigned char *data, ssize_t n)
{
    if (n < MIN_DIGITS + 1 || n > MAX_DIGITS + 1 || data[n - 1] != '\n')
        return false;
    for (ssize_t i = 0; i < n - 1; i++)
        if (data[i] < '0' || data[i] > '9')
            return false;
    return true;
}

#ifdef __linux__
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <linux/magic.h>
#include <poll.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/vfs.h>
#include <sys/wait.h>

enum { HANDSET = 1000, LIMIT_MS = 180000 };
static char client[] = "/usr/local/lib/akita/compact/enroll-client";

static bool output_pipe(int fd, uid_t owner)
{
    struct stat st;
    struct statfs fs;
    int flags = fcntl(fd, F_GETFL);
    return flags >= 0 && (flags & O_ACCMODE) == O_WRONLY &&
           !fstat(fd, &st) && S_ISFIFO(st.st_mode) && st.st_uid == owner &&
           !fstatfs(fd, &fs) && fs.f_type == PIPEFS_MAGIC &&
           !fcntl(fd, F_SETFL, flags | O_NONBLOCK);
}

static bool channel(int pair[2])
{
    int on = 1;
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair))
        return false;
    if (setsockopt(pair[0], SOL_SOCKET, SO_PASSCRED, &on, sizeof(on)) ||
        shutdown(pair[0], SHUT_WR)) {
        close(pair[0]);
        close(pair[1]);
        return false;
    }
    return true;
}

/* With SO_PASSCRED even a zero-length packet has ancillary data. Only
 * a bare zero return with no truncation is EOF. Never wait for a writer
 * that outlived the selected child. */
static bool eof(int fd)
{
    struct msghdr msg = {0};
    return recvmsg(fd, &msg, MSG_DONTWAIT | MSG_CMSG_CLOEXEC) == 0 &&
           !(msg.msg_flags & (MSG_TRUNC | MSG_CTRUNC)) && !msg.msg_controllen;
}

static int transfer(int fd, pid_t pid, uid_t uid, gid_t gid, int status, int output)
{
    if (!WIFEXITED(status))
        return ERROR_EXIT;
    if (WEXITSTATUS(status) == CANCELLED)
        return eof(fd) ? CANCELLED : ERROR_EXIT;
    if (WEXITSTATUS(status) != CONFIRMED)
        return ERROR_EXIT;

    unsigned char frame[MAX_DIGITS + 1] = {0};
    union { struct cmsghdr align; char data[CMSG_SPACE(sizeof(struct ucred))]; } control;
    struct iovec iov = {.iov_base = frame, .iov_len = sizeof(frame)};
    struct msghdr msg = {.msg_iov = &iov, .msg_iovlen = 1, .msg_control = control.data,
                         .msg_controllen = sizeof(control.data)};
    ssize_t n = recvmsg(fd, &msg, MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
    int result = ERROR_EXIT;
    if (valid_frame(frame, n) && !(msg.msg_flags & (MSG_TRUNC | MSG_CTRUNC))) {
        struct cmsghdr *c = CMSG_FIRSTHDR(&msg);
        struct ucred sender;
        if (c && c->cmsg_level == SOL_SOCKET && c->cmsg_type == SCM_CREDENTIALS &&
            c->cmsg_len == CMSG_LEN(sizeof(sender)) && !CMSG_NXTHDR(&msg, c)) {
            memcpy(&sender, CMSG_DATA(c), sizeof(sender));
            if (sender.pid == pid && sender.uid == uid && sender.gid == gid && eof(fd) &&
                write(output, frame, (size_t)n) == n)
                result = CONFIRMED;
        }
    }
    explicit_bzero(frame, sizeof(frame));
    return result;
}

/* Keep the child waitable until its deadline. SIGCHLD is reset before
 * fork so a timed-out child cannot be reaped and its PID reused here. */
static int supervise(int fd, pid_t pid, uid_t uid, gid_t gid, int output, int limit)
{
    struct pollfd child = {.fd = (int)syscall(SYS_pidfd_open, pid, 0), .events = POLLIN};
    bool done = child.fd >= 0 && poll(&child, 1, limit) == 1 && (child.revents & POLLIN);
    if (child.fd >= 0)
        close(child.fd);
    if (!done)
        kill(pid, SIGKILL);
    int status;
    pid_t reaped;
    do {
        reaped = waitpid(pid, &status, 0);
    } while (reaped < 0 && errno == EINTR);
    if (!done || reaped != pid)
        return ERROR_EXIT;
    return transfer(fd, pid, uid, gid, status, output);
}

static void launch(int endpoint, pid_t parent)
{
    char *const argv[] = {client, NULL};
    char *const env[] = {"XDG_RUNTIME_DIR=/run/user/1000", "WAYLAND_DISPLAY=wayland-0", NULL};
    // 0 and 2 are already /dev/null. Never inherit the parent's PIN pipe.
    if (dup2(0, 1) != 1 || dup2(endpoint, 3) != 3 || syscall(SYS_close_range, 4U, ~0U, 0U) ||
        setgroups(0, NULL) || setresgid(HANDSET, HANDSET, HANDSET) ||
        setresuid(HANDSET, HANDSET, HANDSET) || getgroups(0, NULL) != 0 ||
        prctl(PR_SET_PDEATHSIG, SIGKILL, 0L, 0L, 0L) || getppid() != parent)
        _exit(ERROR_EXIT);
    execve(client, argv, env);
    _exit(ERROR_EXIT);
}

int main(int argc, char **argv)
{
    (void)argv;
    umask(077);
    struct stat st;
    if (argc != 1 || getuid() || geteuid() || getgid() || getegid() || getpid() <= 1 ||
        setrlimit(RLIMIT_CORE, &(struct rlimit){0, 0}) || clearenv() || chdir("/") ||
        prctl(PR_SET_DUMPABLE, 0L, 0L, 0L, 0L) || prctl(PR_SET_NO_NEW_PRIVS, 1L, 0L, 0L, 0L) ||
        signal(SIGCHLD, SIG_DFL) == SIG_ERR || signal(SIGPIPE, SIG_IGN) == SIG_ERR ||
        !output_pipe(1, 0) || lstat(client, &st) || !S_ISREG(st.st_mode) || st.st_uid ||
        (st.st_mode & (S_IWGRP | S_IWOTH | S_ISUID | S_ISGID)))
        return ERROR_EXIT;
    int sink = open("/dev/null", O_RDWR);
    if (sink < 0 || dup2(sink, 0) != 0 || dup2(sink, 2) != 2 ||
        syscall(SYS_close_range, 3U, ~0U, 0U))
        return ERROR_EXIT;

    int pair[2];
    if (!channel(pair))
        return ERROR_EXIT;
    pid_t parent = getpid();
    pid_t pid = fork();
    if (pid == 0)
        launch(pair[1], parent);
    close(pair[1]);
    int result = pid < 0 ? ERROR_EXIT : supervise(pair[0], pid, HANDSET, HANDSET, 1, LIMIT_MS);
    close(pair[0]);
    return result;
}
#endif
