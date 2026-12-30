// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.util.Arrays;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;

/** One outbound frame at most, even while the IO handler is busy sending text. */
final class FrameSlot {
    interface Queue { boolean post(Runnable task); }
    interface Guard { void ifCurrent(Runnable submit); }
    private final AtomicBoolean occupied = new AtomicBoolean();

    // Transfers ownership of request. A full slot is an intentional drop.
    // A stopped handler is a failure.
    boolean offer(byte[] request, Queue queue, Guard guard, Consumer<byte[]> send) {
        if (!occupied.compareAndSet(false, true)) {
            Arrays.fill(request, (byte)0);
            return true;
        }
        long started = System.nanoTime();
        boolean posted = false;
        try {
            posted = queue.post(() -> {
                try {
                    // Take the call lock only on the IO thread, after any text.
                    guard.ifCurrent(() -> {
                        if (System.nanoTime() - started < 40_000_000L) send.accept(request);
                    });
                } finally { release(request); }
            });
            return posted;
        } finally {
            if (!posted) release(request);
        }
    }

    private void release(byte[] request) {
        Arrays.fill(request, (byte)0);
        occupied.set(false);
    }
}
