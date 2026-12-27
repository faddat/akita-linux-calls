// SPDX-License-Identifier: GPL-2.0-only
// Compile only this fixture for host tests. It has no real clock or reboot API.
#define AKITA_TIMEOUT_FIXTURE
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static int tick;

static int loader_context(void)
{
    return !getenv("WRONG_CONTEXT");
}

static int start_clock(struct timespec *when)
{
    when->tv_sec = 17000;
    when->tv_nsec = 19;
    return getenv("NO_CLOCK") != NULL;
}

static int wait_until(const struct timespec *when)
{
    tick++;
    if (when->tv_sec != 17000 + tick || when->tv_nsec != 19)
        abort();
    if (getenv("READY_AT") && tick == atoi(getenv("READY_AT"))) {
        FILE *fp = fopen("run/akita/ready", "w");
        if (!fp)
            abort();
        fclose(fp);
    }
    if (tick == 600 && getenv("LOSE_DRIVER"))
        remove("sys/bus/platform/drivers/syscon-reboot-mode/device/of_node");
    return getenv("TIMER_FAILED") != NULL;
}

static void request_bootloader(void)
{
    printf("fake bootloader request at %d\n", tick);
}

#include "../akita-loader-timeout.c"
