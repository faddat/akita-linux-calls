// SPDX-License-Identifier: GPL-2.0-only
// Optional Akita RAM loader child. The only reboot request is RESTART2("bootloader").
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define DT "sys/firmware/devicetree/base"
#define PMU DT "/soc@0/system-controller@15460000"
#define MODE PMU "/reboot-mode"
#define DRIVER "sys/bus/platform/drivers/syscon-reboot-mode"
#define MODES "sys/class/reboot-mode/syscon-reboot-mode/reboot_modes"
#define READY "run/akita/ready"
#define STATUS "run/akita/loader-timeout"

static int same_node(const char *a, const char *b)
{
    struct stat x, y;
    return stat(a, &x) == 0 && stat(b, &y) == 0 &&
           x.st_dev == y.st_dev && x.st_ino == y.st_ino;
}

#ifndef AKITA_TIMEOUT_FIXTURE
#if !defined(__linux__) || !defined(__aarch64__)
#error This helper is only for the ARM64 Linux initramfs
#endif
#include <linux/reboot.h>
#include <sys/syscall.h>
#include <sys/utsname.h>

static int loader_context(void)
{
    struct utsname info;
    return getppid() == 1 && geteuid() == 0 && chdir("/") == 0 &&
           same_node("proc/1/exe", "bin/busybox") &&
           uname(&info) == 0 && strcmp(info.release, AKITA_RELEASE) == 0;
}

static int start_clock(struct timespec *when)
{
    return clock_gettime(CLOCK_BOOTTIME, when);
}

static int wait_until(const struct timespec *when)
{
    int err;
    do {
        err = clock_nanosleep(CLOCK_BOOTTIME, TIMER_ABSTIME, when, NULL);
    } while (err == EINTR);
    return err;
}

static void request_bootloader(void)
{
    syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
            LINUX_REBOOT_CMD_RESTART2, "bootloader");
}
#endif

static void record(const char *event)
{
    FILE *log = fopen(STATUS, "a");
    if (log) {
        fprintf(log, "%s\n", event);
        fclose(log);
    }
    fprintf(stderr, "akita-lab: loader-timeout %s\n", event);
}

static int property(const char *path, const char *expected, size_t length)
{
    char buf[128];
    FILE *fp = fopen(path, "rb");
    if (!fp)
        return 0;
    size_t count = fread(buf, 1, sizeof(buf), fp);
    int ok = !ferror(fp) && count == length && memcmp(buf, expected, length) == 0;
    fclose(fp);
    return ok;
}

#define EQUALS(path, data) property(path, data, sizeof(data) - 1)

// Read entire procfs/sysfs values. The pinned reboot_modes file can include
// a final NUL after the newline. Reject embedded NULs and truncated input.
static int has_token(const char *path, const char *expected, int cmdline)
{
    char buf[8192];
    FILE *fp = fopen(path, "rb");
    if (!fp)
        return 0;
    size_t n = fread(buf, 1, sizeof(buf), fp);
    int bad = ferror(fp) || n == sizeof(buf);
    fclose(fp);
    if (bad || !n)
        return 0;
    if (buf[n - 1] == 0)
        n--;
    if (memchr(buf, 0, n))
        return 0;
    buf[n] = 0;
    int seen = 0;
    const char *ws = " \n\r\t";
    for (char *s = strtok(buf, ws); s; s = strtok(NULL, ws)) {
        if (strcmp(s, expected) == 0)
            seen++;
        else if (cmdline && (!strncmp(s, "reboot=", 7) || !strcmp(s, "--") ||
                             !strcmp(s, "akita.lab=virt")))
            return 0;
    }
    return seen == 1;
}

static int syscon_bound(void)
{
    DIR *dir = opendir(DRIVER);
    if (!dir)
        return 0;
    struct dirent *entry;
    int found = 0;
    while ((entry = readdir(dir))) {
        char path[512];
        if (*entry->d_name == '.')
            continue;
        int n = snprintf(path, sizeof(path), DRIVER "/%s/of_node", entry->d_name);
        if (n > 0 && (size_t)n < sizeof(path) && same_node(path, MODE)) {
            found = 1;
            break;
        }
    }
    closedir(dir);
    return found;
}

// These are DT property bytes. Only the kernel's syscon driver owns the PMU.
static const char *refusal(void)
{
    if (!EQUALS(DT "/compatible", "google,zuma-akita\0google,zuma\0"))
        return "unarmed board";
    if (!has_token("proc/cmdline", "reboot=warm", 1) ||
        !EQUALS("sys/kernel/reboot/mode", "warm\n"))
        return "unarmed warm-reboot";
    if (!EQUALS(PMU "/compatible", "google,zuma-pmu\0") ||
        !EQUALS(MODE "/compatible", "syscon-reboot-mode\0") ||
        !EQUALS(MODE "/offset", "\0\0\x08\x10") ||
        !EQUALS(MODE "/mode-bootloader", "\0\0\0\xfc"))
        return "unarmed device-tree";
    if (!syscon_bound() || !has_token(MODES, "bootloader", 0))
        return "unarmed syscon-driver";
    return NULL;
}

static int disarmed(void)
{
    struct stat st;
    if (stat(READY, &st) == 0)
        record("disarmed verified-root");
    else if (errno != ENOENT)
        record("disarmed marker-error");
    else
        return 0;
    return 1;
}

int main(void)
{
    if (!loader_context())
        return 1;
    const char *reason = refusal();
    if (reason) {
        record(reason);
        return 1;
    }
    struct timespec tick;
    if (start_clock(&tick)) {
        record("unarmed clock");
        return 1;
    }
    record("armed 600");
    for (int i = 0; i < 600; ++i) {
        if (disarmed())
            return 0;
        tick.tv_sec++;
        if (wait_until(&tick)) {
            record("disarmed clock-error");
            return 1;
        }
    }
    if (disarmed())
        return 0;
    reason = refusal();
    if (reason) {
        record(reason);
        return 1;
    }
    record("expired requesting-bootloader");
    if (disarmed())
        return 0;
    request_bootloader();
    // A successful restart never returns. No generic reboot, retry or slot change.
    record("request-returned");
    return 1;
}
