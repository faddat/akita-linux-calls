// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;

import static org.manjaro.mobile.chat.Model.Profile.LAN;
import static org.manjaro.mobile.chat.Model.Profile.PEER;
import static org.manjaro.mobile.chat.Model.Profile.RELAY;

/** Synthetic Y planes, no Android runtime, optics, camera service or files. */
public final class ScanChecks {
    private static int checks;
    private static final int WIDTH = 640, HEIGHT = 480;

    private static void check(boolean passed) {
        if (!passed) throw new AssertionError("Scan check " + checks);
        ++checks;
    }

    private static void reject(Runnable action) {
        try {
            action.run();
            throw new AssertionError("Invalid frame accepted");
        } catch (IllegalArgumentException expected) {
            ++checks;
        }
    }

    private static String ticket(Model.Profile mode, int seed) {
        byte[] url = "https://sample.relay.n0.iroh.link./".getBytes(StandardCharsets.US_ASCII);
        byte[] data = new byte[mode == LAN ? 54 : 48 + url.length];
        Arrays.fill(data, (byte) seed);
        if (mode == LAN) data[32] = 10;
        else System.arraycopy(url, 0, data, 48, url.length);
        return (mode == LAN ? "mm1." : mode == PEER ? "mmp1." : "mmr1.") + Base64.getUrlEncoder()
                .withoutPadding().encodeToString(data);
    }

    private static void embed(ByteBuffer y, int stride, int step, int left, String text,
                              Model.Profile mode) {
        int[] qr = QrCodec.render(text, mode);
        for (int row = 0; row < 320; ++row)
            for (int col = 0; col < 320; ++col)
                y.put(y.position() + (row + 80) * stride + (col + left) * step,
                        (byte) qr[(2 * row) * QrCodec.SIZE + 2 * col]);
    }

    private static String decode(ScanFrame frame, Model.Profile mode) {
        return QrCodec.decode(frame.pixels, frame.width, frame.height, mode);
    }

    private static void planes(Model.Profile mode, int step) {
        int stride = WIDTH * step + 29;
        // A nonzero starting offset, inter-row padding and no padding after the final pixel.
        int bytes = 19 + (HEIGHT - 1) * stride + (WIDTH - 1) * step + 1;
        ByteBuffer y = ByteBuffer.allocateDirect(bytes);
        while (y.hasRemaining()) y.put((byte) 255);
        y.position(19);
        ScanFrame blank = ScanFrame.read(y, WIDTH, HEIGHT, stride, step, 0, 0, WIDTH, HEIGHT, 0);
        check(decode(blank, mode) == null);
        String expected = ticket(mode, 11);
        embed(y, stride, step, 160, expected, mode);
        for (int angle = 0; angle < 360; angle += 90) {
            ScanFrame frame = ScanFrame.read(y.asReadOnlyBuffer(), WIDTH, HEIGHT, stride, step,
                    0, 0, WIDTH, HEIGHT, angle);
            check(frame.width == (angle % 180 == 0 ? WIDTH : HEIGHT));
            check(frame.height == (angle % 180 == 0 ? HEIGHT : WIDTH));
            check(expected.equals(decode(frame, mode)));
            for (Model.Profile other : Model.Profile.values())
                if (mode != other) check(decode(frame, other) == null);
        }
        check(y.position() == 19 && y.remaining() == bytes - 19);
        ScanFrame crop = ScanFrame.read(y, WIDTH, HEIGHT, stride, step, 128, 48, 384, 384, 270);
        check(expected.equals(decode(crop, mode)));
        embed(y, stride, step, 0, expected, mode);
        embed(y, stride, step, 320, ticket(mode, 42), mode);
        check(decode(ScanFrame.read(y, WIDTH, HEIGHT, stride, step, 0, 0, WIDTH, HEIGHT, 0), mode) == null);
        y.limit(bytes - 1);
        reject(() -> ScanFrame.read(y, WIDTH, HEIGHT, stride, step, 0, 0, WIDTH, HEIGHT, 0));
    }

    private static void geometry() {
        check(ScanFrame.score(640, 480) == 0);
        check(ScanFrame.score(1280, 720) < Integer.MAX_VALUE);
        check(ScanFrame.score(1920, 1080) == Integer.MAX_VALUE);
        check(ScanFrame.score(0, 0) == Integer.MAX_VALUE);
        check(ScanFrame.score(Integer.MAX_VALUE, Integer.MAX_VALUE) == Integer.MAX_VALUE);
        check(ScanFrame.rotation(90, 0) == 90 && ScanFrame.rotation(90, 90) == 0);
        check(ScanFrame.rotation(90, 180) == 270 && ScanFrame.rotation(90, 270) == 180);
        reject(() -> ScanFrame.rotation(45, 90));
        reject(() -> ScanFrame.rotation(90, -90));
        ByteBuffer y = ByteBuffer.allocate(320 * 240);
        y.put(0, (byte) 17);
        y.put(319, (byte) 33);
        y.put(319 + 239 * 320, (byte) 49);
        y.put(239 * 320, (byte) 65);
        int[] corners = {17, 65, 49, 33};
        for (int i = 0; i < 4; ++i) {
            ScanFrame frame = ScanFrame.read(y, 320, 240, 320, 1, 0, 0, 320, 240, 90 * i);
            check(frame.pixels[0] == (0xff000000 | corners[i] * 0x010101));
        }
        reject(() -> ScanFrame.read(y, 320, 240, 319, 1, 0, 0, 320, 240, 0));
        reject(() -> ScanFrame.read(y, 320, 240, 320, 0, 0, 0, 320, 240, 0));
        reject(() -> ScanFrame.read(y, 320, 240, 320, 1, 0, 1, 320, 240, 0));
        reject(() -> ScanFrame.read(y, 320, 240, Integer.MAX_VALUE, 1, 0, 0, 320, 240, 0));
        reject(() -> ScanFrame.read(y, 320, 240, 320, 1, -1, 0, 320, 240, 0));
        reject(() -> ScanFrame.read(y, 320, 240, 320, 1, 0, 0, 320, 240, 53));
    }

    private static void lifecycle(Model.Profile mode) {
        String a = ticket(mode, 11), b = ticket(mode, 17);
        String wrong = ticket(mode == RELAY ? PEER : RELAY, 11);
        ScanGate canceled = new ScanGate(mode, 0);
        int stale = canceled.begin(false);
        check(stale > 0 && canceled.asking() && !canceled.start(1));
        canceled.close();
        check(!canceled.permission(stale, true, 2) && !canceled.start(3));
        ScanGate denied = new ScanGate(mode, 0);
        check(denied.permission(denied.begin(false), false, 1));
        check(denied.done() && !denied.start(2));
        ScanGate expired = new ScanGate(mode, 0);
        check(expired.permission(expired.begin(false), true, ScanGate.TIMEOUT));
        check(expired.done() && !expired.start(ScanGate.TIMEOUT));
        ScanGate gate = new ScanGate(mode, 0);
        int fresh = gate.begin(false);
        check(fresh != stale && !gate.permission(stale, true, 2) && gate.asking());
        check(gate.permission(fresh, true, 3) && !gate.permission(fresh, true, 4));
        check(gate.start(5) && !gate.start(6) && gate.live());
        check(gate.offer(wrong, 10) == null && gate.offer(wrong, 200) == null);
        check(gate.offer(a, 400) == null && gate.offer(null, 500) == null);
        check(gate.offer(a, 600) == null && gate.offer(b, 700) == null);
        check(gate.offer(b, 2100) == null);
        check(b.equals(gate.offer(b, 2300)) && gate.done());
        check(gate.offer(b, 2500) == null);
        ScanGate restart = new ScanGate(mode, 0);
        check(restart.begin(true) == 0 && restart.start(1));
        check(restart.offer(a, 3) == null);
        restart.close();
        check(restart.offer(a, 5) == null && !restart.start(7));
        ScanGate idle = new ScanGate(mode, 0);
        idle.begin(true);
        check(idle.start(1) && idle.offer(a, ScanGate.TIMEOUT - 1) == null);
        check(idle.offer(a, ScanGate.TIMEOUT) == null);
    }

    public static void main(String[] args) {
        geometry();
        for (Model.Profile mode : Model.Profile.values()) {
            planes(mode, 1);
            planes(mode, 2);
            lifecycle(mode);
        }
        System.out.println("PASS " + checks + " synthetic scanner checks");
    }
}
