// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;
import static org.manjaro.mobile.chat.Model.Profile.*;
import static org.manjaro.mobile.chat.QrCodec.SIZE;

final class QrChecks {
    private static int checks;

    private static void check(boolean ok) {
        checks++;
        if (!ok) throw new AssertionError("QR check " + checks);
    }

    private static String lan(int ip, int port) {
        byte[] data = new byte[54];
        Arrays.fill(data, (byte) 42);
        data[32] = (byte) ip;
        data[36] = (byte) (port >> 8);
        data[37] = (byte) port;
        return "mm1." + Base64.getUrlEncoder().withoutPadding().encodeToString(data);
    }

    private static String relay(String url) {
        byte[] bytes = url.getBytes(StandardCharsets.US_ASCII);
        byte[] data = new byte[48 + bytes.length];
        Arrays.fill(data, (byte) 12);
        System.arraycopy(bytes, 0, data, 48, bytes.length);
        return "mmr1." + Base64.getUrlEncoder().withoutPadding().encodeToString(data);
    }

    private static String peer(String url) {
        return "mmp1." + relay(url).substring(5);
    }

    private static void roundTrip(String invite, Model.Profile mode) {
        int[] pixels = QrCodec.render(invite, mode);
        check(pixels != null);
        check(invite.equals(QrCodec.decode(pixels, SIZE, SIZE, mode)));
        for (Model.Profile other : Model.Profile.values()) {
            if (mode == other) continue;
            check(!QrCodec.valid(invite, other));
            check(QrCodec.render(invite, other) == null);
            check(QrCodec.decode(pixels, SIZE, SIZE, other) == null);
        }
        int[] rotated = new int[pixels.length];
        int[] pair = new int[2 * pixels.length];
        for (int y = 0; y < SIZE; y++) {
            for (int x = 0; x < SIZE; x++)
                rotated[x * SIZE + SIZE - 1 - y] = pixels[y * SIZE + x];
            System.arraycopy(pixels, y * SIZE, pair, 2 * y * SIZE, SIZE);
            System.arraycopy(pixels, y * SIZE, pair, (2 * y + 1) * SIZE, SIZE);
        }
        check(invite.equals(QrCodec.decode(rotated, SIZE, SIZE, mode)));
        check(QrCodec.decode(pair, 2 * SIZE, SIZE, mode) == null);
        Arrays.fill(pixels, 0xffffffff);
        check(QrCodec.decode(pixels, SIZE, SIZE, mode) == null);
    }

    public static void main(String[] args) throws Exception {
        byte[] input = new byte[8];
        for (long size : new long[]{-1, 0, 7, 9, QrCodec.MAX_BYTES + 1L, Long.MAX_VALUE})
            check(QrCodec.readImage(new ByteArrayInputStream(input), size) == null);
        check(Arrays.equals(input, QrCodec.readImage(new ByteArrayInputStream(input), input.length)));
        String url = "https://sample.relay.n0.iroh.link./";
        String local = lan(10, 4291), remote = relay(url), direct = peer(url);
        roundTrip(local, LAN);
        roundTrip(remote, RELAY);
        roundTrip(direct, PEER);
        check(QrCodec.sample(4032, 3024) == 4);
        check(QrCodec.sample(1024, 768) == 1);
        check(QrCodec.sample(64, 999999999) == 0 && QrCodec.sample(4096, 4096) == 0);
        check(QrCodec.sample(4, 40) == 0 && QrCodec.sample(100, 4609) == 0);
        check(QrCodec.decode(new int[100], 100, 100, LAN) == null);
        for (String bad : new String[]{null, "", local + "\n", " " + local, local + "=", "mm1!",
                "https://example.invalid/", lan(8, 42), lan(10, 0), remote})
            check(!QrCodec.valid(bad, LAN));
        for (String bad : new String[]{null, "", local, remote + "=", remote + " ", "mmr1.a",
                relay("https://example.invalid/"), relay("http://sample.relay.n0.iroh.link./"),
                relay("https://evil@sample.relay.n0.iroh.link./")})
            check(!QrCodec.valid(bad, RELAY));
        for (String bad : new String[]{null, "", direct + "=", direct + " ", "mmp1.a",
                peer("https://example.invalid/"), peer("http://sample.relay.n0.iroh.link./"),
                peer("https://evil@sample.relay.n0.iroh.link./")})
            check(!QrCodec.valid(bad, PEER));

        QrGate gate = new QrGate();
        int old = gate.launch(LAN, 1);
        check(old > 0 && gate.waiting() && gate.launch(LAN, 2) == 0);
        check(!gate.read(old, RELAY, 3) && !gate.busy());
        int id = gate.launch(LAN, 10);
        check(!gate.read(old, LAN, 20) && gate.waiting());
        check(gate.read(id, LAN, 21) && !gate.read(id, LAN, 22));
        check(!gate.finish(id, LAN, 15021, local) && !gate.loaded());
        id = gate.launch(LAN, 100);
        check(!gate.read(id, LAN, 120100) && !gate.busy());
        id = gate.launch(LAN, 10);
        check(gate.read(id, LAN, 20));
        gate.clear();
        check(!gate.finish(id, LAN, 30, local) && !gate.loaded());
        Model model = new Model();
        model.start("10.42.42.42");
        model.ready(new String(new char[64]).replace('\0', '1'), "10.42.42.42:42", local);
        for (boolean empty : new boolean[]{false, true}) {
            id = gate.launch(LAN, 0);
            check(gate.read(id, LAN, 1) && gate.finish(id, LAN, 2, local));
            check(gate.launch(LAN, 3) == 0);
            check(empty == local.equals(gate.consume(model, empty)));
            check(!gate.loaded() && gate.consume(model, true) == null);
        }
        id = gate.launch(RELAY, 0);
        check(gate.read(id, RELAY, 1) && gate.finish(id, RELAY, 2, remote));
        check(gate.consume(model, true) == null);
        // A peer invite and a relay invite can have identical payload bytes.
        // Neither a stale picker result nor the other prefix can change modes.
        id = gate.launch(PEER, 0);
        check(gate.read(id, PEER, 1) && !gate.finish(id, PEER, 2, remote));
        check(!gate.busy() && !gate.loaded());
        id = gate.launch(RELAY, 0);
        check(gate.read(id, RELAY, 1) && !gate.finish(id, RELAY, 2, direct));
        Model internet = new Model();
        internet.select(PEER);
        internet.start(null);
        internet.readyRelay(new String(new char[64]).replace('\0', '1'), "relay.invalid", direct);
        id = gate.launch(PEER, 0);
        check(gate.read(id, PEER, 1) && gate.finish(id, PEER, 2, direct));
        check(direct.equals(gate.consume(internet, true)) && gate.consume(internet, true) == null);
        System.out.println("PASS " + checks + " QR checks, image round trips and picker lifecycle");
    }
}
