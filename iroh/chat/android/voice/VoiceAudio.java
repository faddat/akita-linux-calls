// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.Base64;

/** One short-lived worker per authorized call. All device IO is non-blocking. */
final class VoiceAudio {
    interface Device {
        void open(Runnable interrupted);
        void verify();
        void record(boolean enabled);
        int read(short[] samples, int offset, int count);
        int write(short[] samples, int offset, int count);
        void close();
    }

    interface Sink {
        void capture(VoiceAudio source, String data, long generation);
        void failed(VoiceAudio source);
    }

    static final int SAMPLES = 320;
    static final int RATE = 16000;
    private static final long STALL = 2_000_000_000L;
    private static final long EXPIRE = 80_000_000L;
    private static final int DEPTH = 3;
    private final Device device;
    private final Sink sink;
    private final Thread thread;
    private final ArrayDeque<Frame> queue = new ArrayDeque<>();
    private volatile boolean closed;
    private boolean muted; // only read and written under the generation lock
    private volatile long generation;
    private volatile long heartbeat = System.nanoTime();
    private long sequence = -1;
    private long lastReceived = System.nanoTime(); // main thread only

    private static final class Frame {
        final long received;
        final short[] samples = new short[SAMPLES];
        int offset;

        Frame(byte[] bytes, long polled) {
            received = polled;
            for (int i = 0; i < SAMPLES; i++)
                samples[i] = (short)((bytes[2*i] & 255) | (bytes[2*i + 1] << 8));
        }

        void clear() { Arrays.fill(samples, (short)0); }
    }

    VoiceAudio(Device device, Sink sink, boolean muted) {
        this.device = device;
        this.sink = sink;
        this.muted = muted;
        thread = new Thread(this::pump, "chat-voice");
    }

    void start() {
        heartbeat = System.nanoTime();
        thread.start();
    }

    // The main thread is the only writer. A late callback after both threads
    // stalled must retire this call, even if the worker hasn't woken up yet.
    void pulse(long now) {
        if (closed) return;
        if (now - heartbeat >= STALL) interrupt();
        else heartbeat = now;
    }

    synchronized void mute(boolean value) {
        if (closed || muted == value) return;
        muted = value;
        ++generation;
    }

    synchronized boolean maySend(long token) {
        return !closed && !muted && generation == token && System.nanoTime() - heartbeat < STALL;
    }

    // Serialize the final check AND non-blocking JNI submission with mute
    // and shutdown. Enqueuing text, encoding and waiting never hold this lock.
    synchronized void sendIfCurrent(long token, Runnable submit) {
        if (maySend(token)) submit.run();
    }

    boolean missingAudio(long now) {
        return !closed && now - lastReceived >= 5_000_000_000L;
    }

    synchronized boolean play(long seq, String data, long polled) {
        if (closed || System.nanoTime() - polled >= EXPIRE || seq <= sequence || seq > 0xffff_ffffL
                || data.length() != 856 || !data.endsWith("==")) return false;
        byte[] bytes;
        try {
            bytes = Base64.getDecoder().decode(data);
        } catch (IllegalArgumentException badEncoding) {
            return false;
        }
        try {
            if (bytes.length != 2 * SAMPLES || !Base64.getEncoder().encodeToString(bytes).equals(data))
                return false;
            if (queue.size() >= DEPTH) queue.remove().clear();
            queue.add(new Frame(bytes, polled));
            sequence = seq;
            lastReceived = polled;
            return true;
        } finally {
            Arrays.fill(bytes, (byte)0);
        }
    }

    private synchronized Frame take() { return queue.poll(); }

    private synchronized boolean shutdown() {
        if (closed) return false;
        closed = true;
        while (!queue.isEmpty()) queue.remove().clear();
        if (Thread.currentThread() != thread) thread.interrupt();
        return true;
    }

    void close() { shutdown(); }

    private void interrupt() {
        if (shutdown()) sink.failed(this);
    }

    private void submit(short[] samples, long token) {
        byte[] pcm = new byte[SAMPLES * 2];
        try {
            for (int i = 0; i < samples.length; i++) {
                pcm[2*i] = (byte)samples[i];
                pcm[2*i + 1] = (byte)(samples[i] >> 8);
            }
            String data = Base64.getEncoder().encodeToString(pcm);
            if (maySend(token)) sink.capture(this, data, token);
        } finally {
            Arrays.fill(pcm, (byte)0);
            Arrays.fill(samples, (short)0);
        }
    }

    private void pump() {
        short[] input = new short[SAMPLES];
        Frame playing = null;
        try {
            if (closed) return;
            device.open(this::interrupt);
            long token = -1, readAt = 0, stalledAt = 0, verifyAt = 0, nextRead = 0;
            int offset = 0;
            boolean recording = false;
            while (!closed) {
                long now = System.nanoTime();
                if (now - heartbeat >= STALL) throw new IllegalStateException();
                if (now >= verifyAt) {
                    device.verify();
                    verifyAt = now + 100_000_000L;
                }
                if (token != generation) {
                    // A rapid mute/unmute must flush the old hardware buffer
                    // even if both commands arrived in a single iteration.
                    token = generation;
                    recording = false;
                    device.record(false);
                    Arrays.fill(input, (short)0);
                    offset = 0;
                    if (maySend(token)) {
                        device.record(true);
                        recording = true;
                    }
                    readAt = nextRead = now = System.nanoTime();
                }
                // Only this worker owns the device. A newer permission to
                // send cannot itself mean that capture has been reopened.
                if (recording && maySend(token) && now >= nextRead) {
                    if (now - readAt > STALL) throw new IllegalStateException();
                    int n = device.read(input, offset, SAMPLES - offset);
                    if (n < 0 || n > SAMPLES - offset) throw new IllegalStateException();
                    offset += n;
                    if (offset == SAMPLES) {
                        now = System.nanoTime();
                        if (now - readAt <= EXPIRE) submit(input, token);
                        else Arrays.fill(input, (short)0);
                        // Hardware can return two packets together. Pace reads
                        // at 20 ms with a small allowance for scheduling jitter.
                        nextRead = Math.max(nextRead + 20_000_000L, now + 5_000_000L);
                        readAt = now;
                        offset = 0;
                    }
                }
                if (playing == null) playing = take();
                if (playing != null && !closed) {
                    now = System.nanoTime();
                    if (now - playing.received <= EXPIRE) {
                        int left = SAMPLES - playing.offset;
                        int n = device.write(playing.samples, playing.offset, left);
                        if (n < 0 || n > left) throw new IllegalStateException();
                        playing.offset += n;
                        if (n > 0) stalledAt = 0;
                        else if (stalledAt == 0) stalledAt = now;
                        else if (now - stalledAt > STALL) throw new IllegalStateException();
                    }
                    if (playing.offset == SAMPLES || now - playing.received > EXPIRE) {
                        playing.clear();
                        playing = null;
                    }
                }
                Thread.sleep(3);
            }
        } catch (InterruptedException | RuntimeException | LinkageError stopped) {
            interrupt();
        } finally {
            Arrays.fill(input, (short)0);
            if (playing != null) playing.clear();
            try { device.close(); } finally { interrupt(); }
        }
    }
}
