// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.Base64;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.BooleanSupplier;
import java.util.function.Consumer;
import static org.manjaro.mobile.chat.VoiceState.Command.*;
import static org.manjaro.mobile.chat.VoiceState.Stage.*;

/** JVM only. Synthetic PCM and a fake adapter, without networking or Android. */
public final class VoiceChecks {
    private static final String TOKEN = "0123456789abcdef", OTHER = "123456789abcdef0";
    private static int checks;

    private static void check(boolean pass) {
        if (!pass) throw new AssertionError("voice check " + checks);
        ++checks;
    }

    private static void await(BooleanSupplier done) throws InterruptedException {
        long start = System.nanoTime();
        while (!done.getAsBoolean() && System.nanoTime() - start < 2_000_000_000L) Thread.sleep(3);
        check(done.getAsBoolean());
    }

    private static boolean event(VoiceState state, String type, int id) {
        return state.control("friend", TOKEN, type, id, false);
    }

    private static VoiceState ready() {
        VoiceState state = new VoiceState("friend");
        check(state.ask(false) == 0 && state.ask(true) == 0);
        check(!event(state, "active", 1));
        check(!state.control("other", TOKEN, "ready", 0, false));
        check(event(state, "ready", 0) && state.stage == READY);
        return state;
    }

    private static void reject(Runnable action) {
        try {
            action.run();
            throw new AssertionError("expected a rejected choice");
        } catch (IllegalStateException expected) { ++checks; }
    }

    private static void sharing() {
        Model m = new Model();
        check(!m.relayVoice());
        reject(() -> m.allowRelayVoice(true));
        for (boolean option : new boolean[]{false, true}) {
            check(VoiceState.enabled(Model.Profile.LAN, option));
            check(Arrays.equals(VoiceState.startFields(Model.Profile.LAN, "/test", "192.168.1.1", option),
                    new Object[]{"dir", "/test", "bind", "192.168.1.1", "port", 0, "voice", true}));
        }
        m.select(Model.Profile.RELAY);
        check(!m.relayVoice() && !VoiceState.enabled(m.profile, m.relayVoice()));
        check(Arrays.equals(VoiceState.startFields(m.profile, "/test", null, m.relayVoice()),
                new Object[]{"dir", "/test", "profile", "relay"}));
        m.allowRelayVoice(true);
        m.allowRelayVoice(false);
        check(!m.relayVoice());
        m.allowRelayVoice(true);
        m.select(Model.Profile.LAN);
        check(!m.relayVoice());
        m.select(Model.Profile.RELAY);
        check(!m.relayVoice());
        m.allowRelayVoice(true);
        reject(() -> VoiceState.startFields(m.profile, "/test", "127.0.0.1", true));
        m.start(null);
        reject(() -> m.allowRelayVoice(false));
        check(VoiceState.enabled(m.profile, m.relayVoice()));
        check(Arrays.equals(VoiceState.startFields(m.profile, "/test", null, m.relayVoice()),
                new Object[]{"dir", "/test", "profile", "relay", "relay_voice", true}));
        String local = String.format("%064x", 1), peer = String.format("%064x", 2);
        m.readyRelay(local, "relay.invalid", "mmr1.test");
        m.pin(peer, true);
        m.accept();
        m.connected(peer);
        m.disconnected();
        check(m.relayVoice()); // Same sharing session and invite.
        Model next = new Model();
        next.select(Model.Profile.RELAY);
        next.start(null);
        reject(() -> next.allowRelayVoice(true));
        check(!VoiceState.enabled(next.profile, next.relayVoice()));

        // The Internet path and voice permissions are independent choices.
        Model internet = new Model();
        internet.select(Model.Profile.RELAY);
        internet.tryDirect(true);
        check(internet.profile == Model.Profile.PEER && !internet.relayVoice());
        check(!VoiceState.enabled(internet.profile, internet.relayVoice()));
        check(Arrays.equals(VoiceState.startFields(internet.profile, "/test", null, false),
                new Object[]{"dir", "/test", "profile", "peer"}));
        internet.allowRelayVoice(true);
        internet.tryDirect(false);
        check(internet.profile == Model.Profile.RELAY && internet.relayVoice());
        internet.tryDirect(true);
        check(internet.profile == Model.Profile.PEER && internet.relayVoice());
        internet.select(Model.Profile.LAN);
        internet.select(Model.Profile.PEER);
        check(!internet.relayVoice());
        internet.allowRelayVoice(true);
        internet.start(null);
        reject(() -> internet.allowRelayVoice(false));
        check(VoiceState.enabled(internet.profile, internet.relayVoice()));
        check(Arrays.equals(VoiceState.startFields(internet.profile, "/test", null, internet.relayVoice()),
                new Object[]{"dir", "/test", "profile", "peer", "relay_voice", true}));
        reject(() -> VoiceState.startFields(internet.profile, "/test", "127.0.0.1", true));
        internet.readyRelay(local, "relay.invalid", "mmp1.test");
        internet.pin(peer, true);
        internet.accept();
        internet.connected(peer);
        check(internet.path(peer, "relay") && internet.relayVoice());
        check(internet.path(peer, "direct") && internet.relayVoice());
        internet.disconnected();
        check(internet.route.isEmpty() && internet.relayVoice());
    }

    private static void consent() {
        VoiceState s = ready();
        check(!s.control("friend", OTHER, "unavailable", 0, false));
        check(s.ask(true) == 0);
        int first = s.ask(false);
        check(first > 0 && s.waitingPermission(first));
        check(s.permission(first, false) == NONE && s.stage == READY);
        int stale = s.ask(false);
        check(stale > first && s.permission(first, true) == NONE);
        check(event(s, "ringing", 2) && s.permission(stale, true) == NONE);
        check(s.stage == RINGING && !event(s, "active", 2) && !s.playing(TOKEN, 2));
        check(s.permission(s.ask(true), false) == END && s.stage == ENDING);
        check(!event(s, "active", 2) && event(s, "ended", 2));
        check(s.ask(false) == 0 && event(s, "ready", 0));
        check(!event(s, "ringing", 2) && event(s, "ringing", 4));
        int expired = s.ask(true);
        check(!event(s, "active", 4) && event(s, "ended", 4));
        check(event(s, "ready", 0) && event(s, "ringing", 6));
        int fresh = s.ask(true);
        check(s.permission(expired, true) == NONE && s.waitingPermission(fresh));
        check(s.permission(fresh, true) == ACCEPT && s.permission(fresh, true) == NONE);
        check(!event(s, "active", 4) && !s.control("friend", OTHER, "active", 6, false));
        check(event(s, "active", 6) && s.playing(TOKEN, 6));
        check(!s.playing(TOKEN, 4) && !s.playing(OTHER, 6));
        check(s.end() == END && s.end() == NONE && !s.playing(TOKEN, 6));
        check(event(s, "ended", 6) && event(s, "ready", 0));
        check(s.permission(s.ask(false), true) == CALL);
        check(event(s, "ringing", 8) && s.stage == RINGING);
        check(!event(s, "active", 8) && s.end() == END);
        check(event(s, "unavailable", 0) && !event(s, "ready", 0));

        VoiceState replacement = ready();
        int next = replacement.ask(false);
        check(replacement.permission(fresh, true) == NONE);
        check(replacement.permission(next, true) == CALL && replacement.end() == NONE);
    }

    private static void quickCancel() {
        for (String direction : new String[]{"dialing", "ringing"}) {
            VoiceState s = ready();
            int id = direction.equals("dialing") ? 1 : 2;
            check(s.permission(s.ask(false), true) == CALL);
            check(s.end() == NONE && s.stage == CANCELLING && s.timeoutMillis() == 4000);
            check(s.end() == NONE && s.ask(false) == 0 && s.ask(true) == 0);
            check(!s.control("friend", OTHER, direction, id, false) && s.afterControl() == NONE);
            check(!event(s, "active", id) && !event(s, "ready", 0));
            check(event(s, direction, id) && s.afterControl() == END && s.call == id);
            check(s.stage == ENDING && s.timeoutMillis() == 4000);
            check(s.afterControl() == NONE && !event(s, "active", id) && !s.playing(TOKEN, id));
            check(event(s, "ended", id) && event(s, "ready", 0) && s.stage == READY);
            check(s.permission(s.ask(false), true) == CALL && s.end() == NONE);
            check(!event(s, direction, id) && s.stage == CANCELLING);
            check(event(s, "unavailable", 0) && s.afterControl() == NONE && s.stage == OFF);
        }
    }

    private static void unclaimedDial() {
        VoiceState s = ready();
        check(s.permission(s.ask(false), true) == CALL);
        // The core has already ended a ring when our queued Call reaches it.
        check(event(s, "ringing", 2) && s.afterControl() == NONE);
        check(event(s, "ended", 2) && event(s, "ready", 0));
        check(!s.control("other", TOKEN, "dialing", 1, false));
        check(!s.control("friend", OTHER, "dialing", 1, false));
        check(s.stage == READY && s.call == 0 && s.afterControl() == NONE);
        check(event(s, "dialing", 1) && s.afterControl() == END);
        check(s.call == 1 && s.stage == ENDING && s.timeoutMillis() == 4000);
        check(!event(s, "active", 1) && !s.playing(TOKEN, 1) && s.afterControl() == NONE);
        check(event(s, "ended", 1) && event(s, "ready", 0));
        check(!event(s, "dialing", 1) && s.afterControl() == NONE);

        // A later, explicitly accepted call must not be replaced or ended.
        check(event(s, "ringing", 4) && s.permission(s.ask(true), true) == ACCEPT);
        check(!event(s, "dialing", 3) && s.afterControl() == NONE && s.stage == ACCEPTING);
        check(event(s, "active", 4) && !event(s, "dialing", 3));
        check(s.playing(TOKEN, 4) && s.afterControl() == NONE);
    }

    private static void outgoing() {
        VoiceState s = ready();
        check(s.permission(s.ask(false), true) == CALL);
        check(!event(s, "active", 1) && event(s, "dialing", 1));
        check(event(s, "ended", 1) && event(s, "ready", 0));
        check(s.permission(s.ask(false), true) == CALL && !event(s, "dialing", 1));
        check(event(s, "dialing", 3) && !event(s, "ringing", 4));
        check(!event(s, "active", 1) && event(s, "active", 3) && !s.muted);
        check(s.toggle() == MUTE && s.muted && s.mutePending);
        check(!event(s, "active", 3) && s.muted && s.toggle() == NONE);
        check(s.control("friend", TOKEN, "active", 3, true) && s.muted && !s.mutePending);
        check(!event(s, "active", 3) && s.muted);
        check(s.toggle() == UNMUTE && s.muted && s.mutePending);
        check(!s.control("friend", TOKEN, "active", 3, true) && s.muted);
        check(!event(s, "active", 1) && event(s, "active", 3) && !s.muted);
        check(!event(s, "ended", 1) && s.stage == ACTIVE);
        check(event(s, "unavailable", 0) && s.stage == OFF && !s.playing(TOKEN, 3));
        check(!event(s, "active", 3) && s.toggle() == NONE);
        try {
            new VoiceState("friend").control("friend", "invalid", "ready", 0, false);
            throw new AssertionError();
        } catch (IllegalStateException expected) { ++checks; }
    }

    private static String pattern(int step) {
        byte[] pcm = new byte[640];
        for (int i = 0; i < 320; ++i) {
            int x = (i * step % 511) - 255;
            pcm[i * 2] = (byte)x;
            pcm[i * 2 + 1] = (byte)(x >> 8);
        }
        return Base64.getEncoder().encodeToString(pcm);
    }

    private static final class Counter implements VoiceAudio.Sink {
        final AtomicInteger good = new AtomicInteger(), bad = new AtomicInteger(), failures = new AtomicInteger();
        final String expected = pattern(73);
        volatile long generation = -1;
        @Override public void capture(VoiceAudio source, String data, long token) {
            generation = token;
            (expected.equals(data) ? good : bad).incrementAndGet();
        }
        @Override public void failed(VoiceAudio source) { failures.incrementAndGet(); }
    }

    private static boolean play(VoiceAudio audio, long seq, String data) {
        return audio.play(seq, data, System.nanoTime());
    }

    private static void delayedFrames() throws InterruptedException {
        VoiceAudio audio = new VoiceAudio(new VoiceDevice(null), new Counter(), false);
        FrameSlot slot = new FrameSlot();
        ArrayDeque<Runnable> io = new ArrayDeque<>();
        FrameSlot.Guard guard = send -> audio.sendIfCurrent(0, send);
        AtomicInteger submitted = new AtomicInteger();
        Consumer<byte[]> sender = data -> {
            check(Thread.holdsLock(audio) && data[0] != 0);
            submitted.incrementAndGet();
        };
        byte[] fresh = {1};
        check(slot.offer(fresh, io::add, guard, sender));
        io.remove().run();
        check(fresh[0] == 0 && submitted.get() == 1);
        byte[] late = {1};
        check(slot.offer(late, io::add, guard, sender));
        Thread.sleep(60);
        io.remove().run();
        check(late[0] == 0 && submitted.get() == 1);
        byte[] rejected = {1};
        check(!slot.offer(rejected, task -> false, guard, sender) && rejected[0] == 0);

        // A Mute tap arrives while IO still has a text command ahead of PCM.
        io.add(() -> audio.mute(true));
        byte[] pending = {1};
        check(slot.offer(pending, io::add, guard, sender));
        boolean dropped = true;
        for (int i = 0; i < 100; i++) {
            byte[] extra = {1};
            dropped &= slot.offer(extra, io::add, guard, sender) && extra[0] == 0;
        }
        check(dropped && io.size() == 2);
        io.remove().run();
        audio.mute(false);
        io.remove().run();
        check(io.isEmpty() && submitted.get() == 1 && pending[0] == 0);

        String pcm = pattern(97);
        long polled = System.nanoTime();
        check(!audio.play(0, pcm, polled - 101_000_000L) && audio.play(0, pcm, polled));
        check(!audio.missingAudio(polled + 4_999_999_999L) && audio.missingAudio(polled + 5_000_000_000L));
        check(play(audio, 1, pcm) && !audio.missingAudio(System.nanoTime()));
        byte[] ended = {1};
        check(slot.offer(ended, io::add, send -> audio.sendIfCurrent(2, send), sender));
        audio.close();
        io.remove().run();
        check(submitted.get() == 1 && ended[0] == 0);
    }

    private static void synthetic() throws InterruptedException {
        SyntheticVoice.reset();
        Counter counts = new Counter();
        VoiceAudio audio = new VoiceAudio(new VoiceDevice(null), counts, false);
        audio.start();
        try {
            await(() -> counts.good.get() >= 3);
            check(SyntheticVoice.active() && SyntheticVoice.opens() == 1 && SyntheticVoice.recording());
            String apple = pattern(97);
            check(apple.length() == 856 && !play(audio, -1, apple) && !play(audio, 1L << 32, apple));
            check(!play(audio, 0, "bad") && !play(audio, 0, apple.substring(0, 854)));
            check(!play(audio, 0, "!" + apple.substring(1)));
            check(play(audio, 0, apple) && !play(audio, 0, apple));
            await(() -> SyntheticVoice.matched() == 1);
            long token = counts.generation;
            check(audio.maySend(token));
            audio.mute(true);
            check(!audio.maySend(token));
            await(() -> !SyntheticVoice.recording());
            int previous = counts.good.get();
            check(play(audio, 3, apple) && !play(audio, 2, apple));
            await(() -> SyntheticVoice.matched() == 2);
            Thread.sleep(45);
            check(counts.good.get() == previous && SyntheticVoice.mismatched() == 0);
            audio.mute(false);
            await(() -> counts.good.get() > previous);
            check(!audio.maySend(token) && audio.maySend(counts.generation));
            SyntheticVoice.interrupt();
            await(() -> !SyntheticVoice.active() && counts.failures.get() == 1);
            check(!play(audio, 4, apple) && !audio.maySend(counts.generation));
        } finally { audio.close(); }
        VoiceAudio next = new VoiceAudio(new VoiceDevice(null), counts, true);
        next.start();
        try {
            await(SyntheticVoice::active);
            check(!SyntheticVoice.recording());
            next.mute(false);
            await(SyntheticVoice::recording);
        } finally { next.close(); }
        await(() -> !SyntheticVoice.active());
        check(SyntheticVoice.opens() == 2 && SyntheticVoice.closes() == 2);
        check(counts.bad.get() == 0 && counts.failures.get() == 1);
    }

    private static class Partial implements VoiceAudio.Device {
        volatile boolean closed, fail, revoked;
        volatile int played;
        @Override public void open(Runnable interrupted) {}
        @Override public void verify() { if (revoked) throw new SecurityException(); }
        @Override public void record(boolean enabled) {}
        @Override public int read(short[] buffer, int offset, int count) {
            if (fail) return -1;
            int n = Math.min(count, 71);
            for (int i = offset; i < offset + n; i++) buffer[i] = (short)((i * 73 % 511) - 255);
            return n;
        }
        @Override public int write(short[] buffer, int offset, int count) {
            int n = Math.min(count, 113);
            for (int i = offset; i < offset + n; i++)
                if (buffer[i] != (short)((i * 97 % 511) - 255)) return -1;
            played += n;
            return n;
        }
        @Override public void close() { closed = true; }
    }

    private static final class PausedRelease extends Partial {
        final CountDownLatch released = new CountDownLatch(1), resume = new CountDownLatch(1);
        volatile int starts;
        private boolean recording;

        @Override public void record(boolean enabled) {
            if (enabled) {
                recording = true;
                ++starts;
            } else if (recording) {
                recording = false;
                released.countDown();
                try {
                    if (!resume.await(2, TimeUnit.SECONDS)) throw new IllegalStateException();
                } catch (InterruptedException stopped) {
                    Thread.currentThread().interrupt();
                }
            }
        }

        @Override public int read(short[] buffer, int offset, int count) {
            if (!recording) throw new IllegalStateException();
            return super.read(buffer, offset, count);
        }
    }

    private static void unmuteDuringRelease(boolean latePulse) throws InterruptedException {
        PausedRelease device = new PausedRelease();
        Counter counts = new Counter();
        VoiceAudio audio = new VoiceAudio(device, counts, false);
        audio.start();
        try {
            await(() -> counts.good.get() > 0);
            long old = counts.generation;
            audio.mute(true);
            check(device.released.await(1, TimeUnit.SECONDS));
            int before = counts.good.get();
            // The old token has already released the recorder, but the worker
            // has not yet decided whether to reopen it.
            audio.mute(false);
            audio.mute(true);
            audio.mute(false);
            check(!audio.maySend(old));
            if (latePulse) {
                // Model a UI stall ending before the audio worker wakes up.
                long late = System.nanoTime() + 2_100_000_000L;
                audio.pulse(late);
                audio.pulse(late + 1);
                check(counts.failures.get() == 1);
                device.resume.countDown();
                await(() -> device.closed);
                check(device.starts == 1 && counts.good.get() == before);
            } else {
                audio.pulse(System.nanoTime());
                device.resume.countDown();
                await(() -> counts.good.get() > before);
                check(device.starts == 2 && counts.failures.get() == 0);
                check(counts.generation > old && audio.maySend(counts.generation));
            }
        } finally {
            audio.close();
            device.resume.countDown();
        }
        await(() -> device.closed);
    }

    private static void partialAndExpiry() throws InterruptedException {
        Partial device = new Partial();
        Counter counts = new Counter();
        VoiceAudio audio = new VoiceAudio(device, counts, false);
        check(play(audio, 0, pattern(97)));
        Thread.sleep(110); // Delayed playout must discard this frame.
        audio.start();
        try {
            await(() -> counts.good.get() > 1);
            check(device.played == 0 && play(audio, 1, pattern(97)));
            await(() -> device.played == 320);
            device.fail = true;
            await(() -> device.closed);
            check(counts.good.get() >= 2 && counts.bad.get() == 0 && counts.failures.get() == 1);
        } finally { audio.close(); }
    }

    private static void permissionLoss() throws InterruptedException {
        Partial device = new Partial();
        Counter counts = new Counter();
        VoiceAudio audio = new VoiceAudio(device, counts, true);
        audio.start();
        try {
            check(play(audio, 0, pattern(97)));
            await(() -> device.played == 320);
            device.revoked = true;
            await(() -> device.closed);
            check(counts.failures.get() == 1 && counts.good.get() == 0);
            check(!play(audio, 1, pattern(97)));
        } finally { audio.close(); }
    }

    public static void main(String[] args) throws Exception {
        sharing();
        consent();
        quickCancel();
        unclaimedDial();
        outgoing();
        delayedFrames();
        synthetic();
        partialAndExpiry();
        permissionLoss();
        unmuteDuringRelease(false);
        unmuteDuringRelease(true);
        System.out.println("PASS " + checks + " voice consent and synthetic PCM checks");
    }
}
