// SPDX-License-Identifier: GPL-2.0-only
#define _GNU_SOURCE
#include "session.h"
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <unistd.h>
#ifdef __linux__
#include <sys/prctl.h>
#endif

/* Only an existing, private, local Wayland session. Discard inherited
 * toolkit/debug settings before initializing GTK. No command-line input. */
static int environment(void)
{
    const char *dir = getenv("XDG_RUNTIME_DIR");
    const char *name = getenv("WAYLAND_DISPLAY");
    char runtime[PATH_MAX], display[64], path[PATH_MAX];
    struct stat info;
    if (!dir || *dir != '/' || strlen(dir) >= sizeof(runtime) ||
        !name || strncmp(name, "wayland-", 8) || !name[8] ||
        strspn(name + 8, "0123456789") != strlen(name + 8) || strlen(name) >= sizeof(display))
        return -1;
#ifdef AKITA_FIRST_BOOT
    if (getuid() != 1000 || strcmp(dir, "/run/user/1000") || strcmp(name, "wayland-0"))
        return -1;
#endif
    strcpy(runtime, dir);
    strcpy(display, name);
    int n = snprintf(path, sizeof(path), "%s/%s", runtime, display);
    if (n < 0 || (size_t)n >= sizeof(path) ||
        lstat(runtime, &info) || !S_ISDIR(info.st_mode) || info.st_uid != getuid() ||
        (info.st_mode & 0777) != 0700 ||
        lstat(path, &info) || !S_ISSOCK(info.st_mode) || info.st_uid != getuid())
        return -1;
#ifdef __linux__
    if (clearenv() || prctl(PR_SET_DUMPABLE, 0L, 0L, 0L, 0L) ||
        prctl(PR_SET_NO_NEW_PRIVS, 1L, 0L, 0L, 0L))
        return -1;
#else
    return -1;
#endif
    return setenv("XDG_RUNTIME_DIR", runtime, 1) || setenv("WAYLAND_DISPLAY", display, 1) ||
           setenv("HOME", runtime, 1) || setenv("LANG", "C.UTF-8", 1) ||
           setenv("GDK_BACKEND", "wayland", 1) || setenv("NO_AT_BRIDGE", "1", 1) ||
           setenv("GSETTINGS_BACKEND", "memory", 1) || setenv("GIO_USE_VFS", "local", 1);
}

int main(int argc, char **argv)
{
    (void)argv;
    umask(077);
    if (argc != 1 || !getuid() || geteuid() != getuid() || getegid() != getgid() ||
        setrlimit(RLIMIT_CORE, &(struct rlimit){0, 0}) || environment() ||
        signal(SIGPIPE, SIG_IGN) == SIG_ERR)
        return ERROR_EXIT;
    int sink = open("/dev/null", O_RDWR);
    if (sink < 0)
        return ERROR_EXIT;
    for (int fd = 0; fd <= 2; fd++)
        if (dup2(sink, fd) < 0)
            return ERROR_EXIT;
    if (sink > 2)
        close(sink);
#ifdef AKITA_FIRST_BOOT
    return run_client(touch_ui);
#else
    return run_demo(touch_ui);
#endif
}
