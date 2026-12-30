// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.app.Activity;
import android.app.Instrumentation;
import android.os.Bundle;
import android.os.SystemClock;
import android.system.Os;
import org.json.JSONObject;
import java.io.File;
import java.util.UUID;

/** Explicit instrumentation only. Use two Rust cores and fresh, isolated test identities. */
public final class Smoke extends Instrumentation {
    private long deadline;
    private String phase = "start";

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        start();
    }

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private final class Endpoint implements AutoCloseable {
        final boolean second;
        final File root;
        final File key;
        String invite;
        String identity;
        String addr;
        boolean started;

        Endpoint(boolean second) throws Exception {
            this.second = second;
            root = Session.privateRoot(getTargetContext(), "test-" + UUID.randomUUID());
            key = new File(root, "identity");
        }

        private byte[] poll() {
            return second ? TestPeer.poll() : Bridge.poll();
        }

        private JSONObject event(String type, Object... fields) throws Exception {
            long until = Math.min(deadline, SystemClock.elapsedRealtime() + 12000);
            while (SystemClock.elapsedRealtime() < until) {
                byte[] data = poll();
                if (data == null) { SystemClock.sleep(80); continue; }
                JSONObject obj = Session.decode(data);
                check(type.equals(obj.get("type")));
                for (int i = 0; i < fields.length; i += 2)
                    check(fields[i + 1].equals(obj.get((String)fields[i])));
                return obj;
            }
            throw new AssertionError();
        }

        private void command(String type, Object... fields) {
            byte[] input = Session.json(type, fields);
            check((second ? TestPeer.command(input) : Bridge.command(input)) == 0);
        }

        private void ready() throws Exception {
            byte[] request = Session.json("start", "dir", root.getAbsolutePath(),
                    "bind", "127.0.0.1", "port", 0);
            check((second ? TestPeer.start(request) : Bridge.start(request)) == 0);
            started = true;
            check((second ? TestPeer.start(request) : Bridge.start(request)) != 0);
            JSONObject e = event("ready");
            Model model = new Model();
            model.start("127.0.0.1");
            model.ready(e.getString("id"), e.getString("addr"), e.getString("invite"));
            identity = model.local;
            invite = model.invite;
            addr = model.address;
            check((Os.lstat(key.getAbsolutePath()).st_mode & 07777) == 0600);
        }

        private void request(Endpoint other) throws Exception {
            command("connect", "invite", other.invite);
            event("connecting", "peer", other.identity);
            other.event("incoming", "peer", identity);
            SystemClock.sleep(160);
            check(poll() == null && other.poll() == null);
        }

        private void accept(Endpoint caller) throws Exception {
            command("accept", "peer", caller.identity);
            event("connected", "peer", caller.identity);
            caller.event("connected", "peer", identity);
        }

        private void send(Endpoint other, int tag, String text) throws Exception {
            command("send", "tag", tag, "text", text);
            other.event("message", "peer", identity, "tag", tag, "text", text);
            event("delivered", "tag", tag);
        }

        private void stop() {
            if (!started) return;
            if (second) TestPeer.stop(); else Bridge.stop();
            started = false;
        }

        @Override public void close() {
            try { stop(); }
            finally {
                check(!key.exists() || key.delete());
                check(root.delete());
            }
        }
    }

    // Build and decode relay configuration in memory only. Never pass this to either DSO.
    private void profiles() throws Exception {
        Model m = new Model();
        check(m.profile == Model.Profile.LAN);
        JSONObject local = Session.decode(Session.json("start",
                m.profile.startFields("/test/local", "127.0.0.1")));
        check(local.length() == 4 && local.getString("type").equals("start")
                && local.getString("dir").equals("/test/local")
                && local.getString("bind").equals("127.0.0.1") && local.getInt("port") == 0);
        m.select(Model.Profile.RELAY);
        check(m.phase == Model.Phase.OFF);
        JSONObject relay = Session.decode(Session.json("start",
                m.profile.startFields("/test/relay", null)));
        check(relay.length() == 3 && relay.getString("type").equals("start")
                && relay.getString("dir").equals("/test/relay")
                && relay.getString("profile").equals("relay"));
        m.tryDirect(true);
        JSONObject peer = Session.decode(Session.json("start",
                m.profile.startFields("/test/relay", null)));
        check(peer.length() == 3 && peer.getString("type").equals("start")
                && peer.getString("dir").equals(relay.getString("dir"))
                && peer.getString("profile").equals("peer"));
    }

    private void test() throws Exception {
        deadline = SystemClock.elapsedRealtime() + 75000;
        phase = "profiles";
        profiles();
        try (Endpoint a = new Endpoint(false); Endpoint b = new Endpoint(true)) {
            phase = "local_ready";
            a.ready();
            phase = "peer_ready";
            b.ready();
            check(!a.identity.equals(b.identity) && !a.addr.equals(b.addr));
            phase = "validation";
            a.command("send", "tag", 1, "text", "សួស្តី\n🌿");
            a.event("error", "code", "not_connected");
            a.command("connect", "invite", a.invite);
            a.event("error", "code", "self_peer");
            phase = "request";
            a.request(b);
            b.command("accept", "peer", b.identity);
            b.event("error", "code", "wrong_peer");
            phase = "decline";
            b.command("decline", "peer", a.identity);
            b.event("disconnected", "reason", "declined");
            a.event("disconnected", "reason", "declined");
            phase = "redial";
            b.request(a);
            a.accept(b);
            phase = "unicode";
            a.send(b, 1, "សួស្តី\nHello, 🌿\tManjaro");
            b.send(a, 1, "🫧 שלום «ទទួលបាន»");
            StringBuilder boundary = new StringBuilder();
            for (int n = 0; n < 1024; n++) boundary.append("🌿");
            phase = "limits";
            a.send(b, 2, boundary.toString());
            a.command("send", "tag", 3, "text", boundary.append("!").toString());
            a.event("error", "code", "invalid_text");
            a.command("send", "tag", 2, "text", "duplicate tag");
            a.event("error", "code", "invalid_tag");
            phase = "disconnect";
            a.command("disconnect");
            a.event("disconnected", "reason", "ended");
            b.event("disconnected", "reason", "ended");
            phase = "restart";
            String saved = a.identity;
            String oldInvite = a.invite;
            a.stop();
            a.ready();
            check(saved.equals(a.identity) && !oldInvite.equals(a.invite));
            phase = "reconnect";
            a.request(b);
            b.accept(a);
            b.send(a, 2, "Reconnected");
            b.command("disconnect");
            b.event("disconnected", "reason", "ended");
            a.event("disconnected", "reason", "ended");
            phase = "cleanup";
        }
        phase = "complete";
    }

    @Override public void onStart() {
        boolean passed;
        try { test(); passed = true; }
        catch (Exception | AssertionError | LinkageError e) { passed = false; }
        Bundle result = new Bundle();
        result.putString("loopback", passed ? "PASS" : "FAIL");
        result.putString("phase", phase);
        finish(passed ? Activity.RESULT_OK : Activity.RESULT_CANCELED, result);
    }
}
