/* SPDX-License-Identifier: GPL-2.0-only */
/* Link-only smoke test. No endpoints are created and this file is never run. */
#include "mm_chat.h"

int main(void) {
    int result = mm_start("{}");
    result |= mm_command("{}");
    mm_free(mm_poll());
    mm_stop();
    return result;
}
