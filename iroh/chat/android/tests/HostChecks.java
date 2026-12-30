// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.Set;
import static org.manjaro.mobile.chat.Model.Phase.*;

/** No Android runtime, network, persistent identity or peer is involved. */
public final class HostChecks {
    static final String A = repeat("a", 64), B = repeat("b", 64);
    static int count;

    static String repeat(String s, int n) {
        StringBuilder text = new StringBuilder();
        for (int i = 0; i < n; ++i) text.append(s);
        return text.toString();
    }

    static void check(boolean ok) {
        if (!ok) throw new AssertionError("Check " + count);
        ++count;
    }

    static void reject(Runnable operation) {
        try {
            operation.run();
            throw new AssertionError("Missing rejection");
        } catch (IllegalStateException expected) { ++count; }
    }

    static void validation() {
        for (String addr : new String[]{"10.0.0.1", "172.16.1.1", "172.31.0.1", "192.168.1.1",
                "169.254.1.1", "169.254.254.254", "127.0.0.1"}) check(Model.ipv4(addr));
        for (String addr : new String[]{"127.0.0.2", "172.32.1.1", "172.15.0.2", "192.169.0.1",
                "169.254.0.1", "169.254.255.1", "10.0.00.1", "10.256.1.2", "0.0.0.0",
                "8.8.8.8", "fe80::1", "localhost", "192.168.0.1:3"}) check(!Model.ipv4(addr));
        check("opaque".equals(Model.invite("  opaque \n\r")));
        check(Model.invite(repeat("a", 256)) != null);
        for (String bad : new String[]{"", repeat("a", 257), "a b", "x\0", "ហេ"}) check(Model.invite(bad) == null);
        check("Hello\nសួស្តី\t🌿".equals(Model.text("Hello\r\nសួស្តី\t🌿")));
        check(Model.text(repeat("🌿", 1024)) != null);
        for (String bad : new String[]{"", " ", "\u00a0", "x\0y", "a\rb", "a\u0085", "\ud800",
                "\udc00", "x\u007f", repeat("🌿", 1025), repeat("a", 4097)}) check(Model.text(bad) == null);
    }

    static void addressSelection() {
        Model model = new Model();
        String wifi = "192.168.1.50", usb = "169.254.3.2", local = "127.0.0.1";
        Set<String> active = new LinkedHashSet<>(Arrays.asList(wifi, usb, local));
        Set<String> remaining = new LinkedHashSet<>(Arrays.asList(wifi, local));
        Set<String> scanning = Collections.emptySet();
        check(Model.addressAfterScan(null, scanning) == null);
        check(wifi.equals(Model.addressAfterScan(null, active)));
        // The picker can stop the activity, invalidating its old list but not the user's choice.
        check(!model.canStart(usb, scanning));
        check(usb.equals(Model.addressAfterScan(usb, active)));
        check(local.equals(Model.addressAfterScan(local, active)));
        check(model.canStart(usb, active) && !model.canStart(usb, remaining));
        String missing = Model.addressAfterScan(usb, remaining);
        check(missing.isEmpty() && !model.canStart(missing, remaining));
        check(Model.addressAfterScan(missing, active).isEmpty());
        check(model.canStart(wifi, remaining));
        model.select(Model.Profile.RELAY);
        check(model.canStart(missing, scanning));
        model.start(null);
        check(!model.canStart(missing, scanning));
    }

    static void profiles() {
        Model m = new Model();
        check(m.profile == Model.Profile.LAN && m.phase == OFF);
        check(!Model.Profile.LAN.directory.equals(Model.Profile.RELAY.directory));
        check(Model.Profile.LAN.directory.equals("mm-chat"));
        check(Arrays.equals(m.profile.startFields("/test/local", "127.0.0.1"),
                new Object[]{"dir", "/test/local", "bind", "127.0.0.1", "port", 0}));
        reject(() -> m.profile.startFields("/test/local", null));
        String ticket = "mmr1." + repeat("a", 249) + "_-";
        check(ticket.length() == 256 && m.ticket(ticket) == null);
        m.select(Model.Profile.RELAY);
        check(m.phase == OFF && m.address.isEmpty() && m.invite.isEmpty());
        check(Arrays.equals(m.profile.startFields("/test/relay", null),
                new Object[]{"dir", "/test/relay", "profile", "relay"}));
        reject(() -> m.profile.startFields("/test/relay", "127.0.0.1"));
        reject(() -> m.start("192.168.1.1"));
        check(ticket.equals(m.ticket("  " + ticket + "\n")));
        for (String bad : new String[]{"mm1.A", "mmr1.", ticket + "x", "mmr1.test=",
                "mmr1.a b", "mmr1.//", "mmr1.សួស្តី", "mmr1.."})
            check(m.ticket(bad) == null);
        m.start(null);
        check(m.phase == STARTING && m.address.isEmpty());
        reject(() -> m.select(Model.Profile.LAN));
        reject(() -> m.ready(A, "127.0.0.1:1234", "mm1.alice"));
        reject(() -> m.readyRelay(A, "relay.example", "mm1.local"));
        reject(() -> m.readyRelay("bad", "relay.example", ticket));
        for (String host : new String[]{"", ".", "relay..example", "-host", "bad/host",
                "host:443", "x\\y", "bad\nname", repeat("x", 64)})
            reject(() -> m.readyRelay(A, host, ticket));
        m.readyRelay(A, "s1.relay.example.", ticket);
        check(m.phase == READY && m.relayHost.equals("s1.relay.example.") && m.address.isEmpty());
        check(m.shouldStop("relay_unavailable") && !m.shouldStop("invalid_invite"));
        m.pin(B, true);
        m.accept();
        m.connected(B);
        check(m.phase == CHAT && m.shouldStop("relay_lost"));
        check(!m.path(B, "direct") && m.route.isEmpty());
        m.disconnected();
        check(m.profile == Model.Profile.RELAY && m.invite.equals(ticket));
        Model next = new Model();
        check(next.profile == Model.Profile.LAN && next.relayHost.isEmpty());
        next.start("127.0.0.1");
        reject(() -> next.readyRelay(A, "host", ticket));
        reject(() -> next.ready(A, "127.0.0.1:1", ticket));
    }

    static void internetPeer() {
        Model m = new Model();
        String ticket = "mmp1." + repeat("a", 249) + "_-";
        String relay = "mmr1." + ticket.substring(5);
        check(m.ticket(ticket) == null && m.route.isEmpty());
        m.select(Model.Profile.RELAY);
        check(m.ticket(ticket) == null);
        m.tryDirect(true);
        check(m.profile == Model.Profile.PEER && m.profile.directory.equals("mm-chat-relay"));
        check(m.profile.directory.equals(Model.Profile.RELAY.directory));
        check(m.canStart(null, Collections.emptySet()));
        check(Arrays.equals(m.profile.startFields("/test/relay", null),
                new Object[]{"dir", "/test/relay", "profile", "peer"}));
        reject(() -> m.profile.startFields("/test/relay", "127.0.0.1"));
        reject(() -> m.start("127.0.0.1"));
        check(ticket.equals(m.ticket("\t" + ticket + "\n")));
        for (String bad : new String[]{"mm1.a", relay, "mmp1.", ticket + "x", "mmp1.a=",
                "mmp1.x y", "mmp1.//", "mmp1.សួស្តី", "mmp1.."})
            check(m.ticket(bad) == null);
        m.tryDirect(false);
        check(m.profile == Model.Profile.RELAY && m.ticket(ticket) == null);
        m.select(Model.Profile.PEER);
        m.start(null);
        reject(() -> m.tryDirect(false));
        reject(() -> m.ready(A, "127.0.0.1:1", ticket));
        reject(() -> m.readyRelay(A, "relay.invalid", relay));
        reject(() -> m.readyRelay(A, "bad/host", ticket));
        m.readyRelay(A, "relay.invalid", ticket);
        check(m.phase == READY && m.address.isEmpty() && m.relayHost.equals("relay.invalid"));
        check(!m.path(B, "direct") && m.route.isEmpty());
        m.dial();
        m.pin(B, false);
        check(!m.path(B, "direct") && m.route.isEmpty());
        m.connected(B);
        check(m.phase == VERIFY && m.route.equals("checking") && !m.canSend());
        check(m.path(B, "direct") && m.route.equals("direct") && !m.canSend());
        m.verified();
        for (String bad : new String[]{null, "", "unknown", "DIRECT", "direct ", " relay"}) {
            check(m.path(B, bad) && m.route.equals("checking"));
            check(m.path(B, "direct") && m.route.equals("direct"));
        }
        for (String other : new String[]{null, "", A, "other"})
            check(!m.path(other, "relay") && m.route.equals("direct"));
        check(m.path(B, "checking") && m.route.equals("checking"));
        check(m.path(B, "relay") && m.route.equals("relay"));
        check(m.phase == CHAT && m.canSend() && B.equals(m.peer));
        m.ending();
        check(!m.path(B, "direct"));
        m.disconnected();
        check(m.profile == Model.Profile.PEER && m.invite.equals(ticket) && m.route.isEmpty());
        check(!m.path(B, "relay") && m.route.isEmpty());
        String other = repeat("c", 64);
        m.pin(other, true);
        m.accept();
        check(!m.path(other, "direct"));
        m.connected(other);
        check(m.phase == CHAT && m.route.equals("checking"));
        check(!m.path(B, "relay") && m.route.equals("checking"));
        check(m.path(other, "direct") && m.route.equals("direct"));
        m.disconnected();
        check(m.route.isEmpty() && new Model().profile == Model.Profile.LAN);
    }

    static void lifecycle() {
        Model m = new Model();
        reject(() -> m.start("0.0.0.0"));
        m.start("127.0.0.1");
        reject(() -> m.ready(A, "127.0.0.1:0", "test"));
        reject(() -> m.ready(A, "127.0.0.1:65536", "test"));
        reject(() -> m.ready(A, "10.0.0.1:1", "test"));
        m.ready(A, "127.0.0.1:17710", "test");
        reject(() -> m.pin(A, true));
        reject(() -> m.pin("b", true));
        m.dial();
        m.rejected();
        check(m.phase == READY);
        m.pin(B, true);
        reject(() -> m.connected(B));
        m.ending();
        m.disconnected();
        check(m.phase == READY && m.peer.isEmpty() && m.invite.equals("test"));
        m.dial();
        m.pin(B, false);
        reject(() -> m.connected(A));
        m.connected(B);
        check(m.phase == VERIFY && !m.canSend());
        check(!m.path(B, "direct") && m.route.isEmpty());
        reject(() -> m.send("not verified"));
        check(!m.incoming(B, "wait", 1));
        reject(() -> m.incoming(A, "wrong peer", 2));
        m.verified();
        int tag = m.send("hello");
        check(tag == 1 && m.messages.size() == 2);
        m.delivered(77);
        check(!m.messages.get(1).delivered);
        m.delivered(tag);
        check(m.messages.get(1).delivered && !m.messages.get(0).delivered);
        for (int i = 0; i < 32; i++) m.send("queued");
        check(!m.canSend());
        reject(() -> m.send("overflow"));
        m.delivered(2);
        check(m.canSend());
        for (int i = 2; i <= 150; i++) m.incoming(B, "a", i);
        check(m.trimmed && m.messages.size() == Model.HISTORY);
        m.ending();
        m.disconnected();
        check(m.messages.isEmpty() && !m.trimmed && m.phase == READY);
        m.pin(B, true);
        m.accept();
        m.connected(B);
        check(m.phase == CHAT && m.send("again") == 34);
        m.delivered(1);
        check(!m.messages.get(0).delivered);
        m.disconnected();
    }

    static void bridge() {
        byte[] unicode = "{\"text\":\"សួស្តី\\n🌿\"}".getBytes(StandardCharsets.UTF_8);
        check(Bridge.start(unicode) == 0);
        byte[] other = "other".getBytes(StandardCharsets.UTF_8);
        check(TestPeer.start(other) == 0);
        check(Arrays.equals(TestPeer.poll(), other));
        TestPeer.stop();
        check(Arrays.equals(Bridge.poll(), unicode));
        check(Bridge.poll() == null);
        check(Bridge.command(null) != 0 && Bridge.command(new byte[0]) != 0);
        check(Bridge.command(new byte[]{1, 0, 2}) != 0);
        byte[] limit = new byte[32768];
        Arrays.fill(limit, (byte)'a');
        check(Bridge.command(limit) == 0 && Arrays.equals(Bridge.poll(), limit));
        check(Bridge.command(Arrays.copyOf(limit, limit.length + 1)) != 0);
        check(Bridge.command(unicode) == 0 && Arrays.equals(Bridge.poll(), unicode));
        Bridge.stop();
    }

    public static void main(String[] args) {
        validation();
        addressSelection();
        profiles();
        internetPeer();
        lifecycle();
        bridge();
        System.out.println("Host model and JNI checks passed (" + count + ")");
    }
}
