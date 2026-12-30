// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;

/** Test-only substitute for voice/VoiceDevice.java. No Android audio APIs. */
public final class SyntheticVoice {
    private SyntheticVoice() {}
    static final AtomicReference<VoiceDevice> current = new AtomicReference<>();
    static final AtomicInteger opens = new AtomicInteger(), closes = new AtomicInteger();
    static final AtomicInteger captured = new AtomicInteger(), matched = new AtomicInteger();
    static final AtomicInteger mismatched = new AtomicInteger();

    public static void reset() {
        if (active()) throw new IllegalStateException();
        for (AtomicInteger c : new AtomicInteger[]{opens, closes, captured, matched, mismatched}) c.set(0);
    }
    public static int opens() { return opens.get(); }
    public static int closes() { return closes.get(); }
    public static int captured() { return captured.get(); }
    public static int received() { return matched() + mismatched(); }
    public static int matched() { return matched.get(); }
    public static int mismatched() { return mismatched.get(); }
    public static boolean active() { return current.get() != null; }
    public static boolean recording() {
        VoiceDevice d = current.get();
        return d != null && d.recording;
    }
    public static void interrupt() {
        VoiceDevice d = current.get();
        if (d != null) d.interrupted.run();
    }
}

final class VoiceDevice implements VoiceAudio.Device {
    volatile boolean recording;
    Runnable interrupted;
    private long next;

    VoiceDevice(Object ignored) {}

    @Override public void open(Runnable interrupted) {
        this.interrupted = interrupted;
        if (!SyntheticVoice.current.compareAndSet(null, this)) throw new IllegalStateException();
        SyntheticVoice.opens.incrementAndGet();
    }

    @Override public void verify() {}

    @Override public void record(boolean enabled) {
        recording = enabled;
        next = System.nanoTime() + 20_000_000L;
    }

    @Override public int read(short[] frame, int offset, int count) {
        if (!recording || offset != 0 || count != 320) throw new IllegalStateException();
        long now = System.nanoTime();
        if (now < next) return 0;
        next = Math.max(next + 20_000_000L, now + 10_000_000L);
        for (int i = 0; i < count; ++i) frame[i] = (short)((i * 73 % 511) - 255);
        SyntheticVoice.captured.incrementAndGet();
        return count;
    }

    @Override public int write(short[] frame, int offset, int count) {
        boolean expected = offset == 0 && count == 320;
        for (int i = 0; i < count; ++i) expected &= frame[i] == (short)((i * 97 % 511) - 255);
        (expected ? SyntheticVoice.matched : SyntheticVoice.mismatched).incrementAndGet();
        return count;
    }

    @Override public void close() {
        recording = false;
        if (SyntheticVoice.current.get() == this) {
            SyntheticVoice.closes.incrementAndGet();
            SyntheticVoice.current.compareAndSet(this, null);
        }
    }
}
