// SPDX-License-Identifier: GPL-2.0-only
#define _POSIX_C_SOURCE 200809L
#include "session.h"
#include "entry.h"
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

/* A single frame fits in an empty pipe. Do not consume anything until
 * the writer has exited successfully. Never wait for a leaked writer. */
int run_demo(int (*ui)(int))
{
    int channel[2];
    if (pipe(channel) != 0)
        return ERROR_EXIT;
    if (fcntl(channel[0], F_SETFD, FD_CLOEXEC) < 0 ||
        fcntl(channel[1], F_SETFD, FD_CLOEXEC) < 0 ||
        fcntl(channel[0], F_SETFL, O_NONBLOCK) < 0) {
        close(channel[0]);
        close(channel[1]);
        return ERROR_EXIT;
    }
    pid_t child = fork();
    if (child == 0) {
        close(channel[0]);
        int status = ui(channel[1]);
        close(channel[1]);
        _exit(status);
    }
    close(channel[1]);
    if (child < 0) {
        close(channel[0]);
        return ERROR_EXIT;
    }
    int result = ERROR_EXIT;
    for (int i = 0; i < 1800; i++) {
        int status;
        pid_t done = waitpid(child, &status, WNOHANG);
        if (done == child) {
            if (WIFEXITED(status)) {
                if (WEXITSTATUS(status) == CONFIRMED && discard_frame(channel[0]))
                    result = CONFIRMED;
                if (WEXITSTATUS(status) == CANCELLED)
                    result = CANCELLED;
            }
            close(channel[0]);
            return result;
        }
        if (done < 0 && errno != EINTR) {
            close(channel[0]);
            return ERROR_EXIT;
        }
        nanosleep(&(struct timespec){.tv_nsec = 100000000}, NULL);
    }
    close(channel[0]);
    kill(child, SIGKILL);
    while (waitpid(child, NULL, 0) < 0 && errno == EINTR) {}
    return ERROR_EXIT;
}
