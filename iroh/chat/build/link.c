/* SPDX-License-Identifier: GPL-2.0-only */
/* Link-only smoke test. No endpoints are created and this file is never run. */
#include "mm_chat.h"

int main(void) {
    int result = mm_start("{}");
#ifdef MM_VOICE
    result |= mm_voice_version() != 1;
#endif
    result |= mm_command("{}");
    mm_free(mm_poll());
#ifdef __APPLE__
    mm_free(mm_qr_decode(0, 0, 0, 0));
#endif
    mm_stop();
    return result;
}
