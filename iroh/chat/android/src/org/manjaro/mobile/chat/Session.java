// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.content.Context;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.Process;
import android.system.ErrnoException;
import android.system.Os;
import android.system.OsConstants;
import android.system.StructStat;
import org.json.JSONException;
import org.json.JSONObject;
import java.io.File;
import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

/** Serialize starts, commands, polling and shutdown across activity lifetimes. */
final class Session {
    interface Listener {
        void events(List<JSONObject> batch);
        void failed(String reason);
    }

    private static final Handler MAIN = new Handler(Looper.getMainLooper());
    private static final Handler IO;
    private static Session owner; // IO thread only
    static {
        HandlerThread thread = new HandlerThread("foreground-chat");
        thread.start();
        IO = new Handler(thread.getLooper());
    }

    private final Listener listener;
    private volatile boolean closed;
    private final Runnable poll = this::drain;

    Session(Listener listener) {
        this.listener = listener;
    }

    interface Addresses { void update(Map<String, String> addresses); }
    static void scan(Context context, Addresses callback) {
        Context app = context.getApplicationContext();
        IO.post(() -> {
            Map<String, String> choices = Networks.current(app);
            MAIN.post(() -> callback.update(choices));
        });
    }

    static File privateRoot(Context context, String name) throws IOException, ErrnoException {
        File base = context.getNoBackupFilesDir();
        if (base == null || !name.matches("[a-z0-9-]{1,60}")) throw new IOException();
        File dir = new File(base, name);
        try {
            Os.mkdir(dir.getAbsolutePath(), 0700);
            // A freshly created child may inherit the parent directory's setgid bit.
            Os.chmod(dir.getAbsolutePath(), 0700);
        } catch (ErrnoException e) {
            if (e.errno != OsConstants.EEXIST) throw e;
        }
        StructStat state = Os.lstat(dir.getAbsolutePath());
        if (!OsConstants.S_ISDIR(state.st_mode) || state.st_uid != Process.myUid()
                || (state.st_mode & 07777) != 0700) throw new IOException();
        return dir;
    }

    static byte[] json(String type, Object... fields) {
        try {
            JSONObject request = new JSONObject().put("type", type);
            for (int i = 0; i < fields.length; i += 2) request.put((String)fields[i], fields[i + 1]);
            return request.toString().getBytes(StandardCharsets.UTF_8);
        } catch (JSONException e) {
            throw new IllegalArgumentException();
        }
    }

    static JSONObject decode(byte[] bytes) throws Exception {
        try {
            String raw = StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(bytes)).toString();
            return new JSONObject(raw);
        } finally {
            Arrays.fill(bytes, (byte)0);
        }
    }

    void start(Context context, Model.Profile profile, String bind) {
        Context app = context.getApplicationContext();
        IO.post(() -> {
            if (closed) return;
            if (owner != null) { fail("busy"); return; }
            if (profile == Model.Profile.LAN && !Networks.current(app).containsKey(bind)) {
                fail("bind_failed");
                return;
            }
            try {
                File dir = privateRoot(app, profile.directory);
                byte[] request = json("start", profile.startFields(dir.getAbsolutePath(), bind));
                if (closed) return;
                owner = this;
                if (Bridge.start(request) != 0) { fail("invalid_start"); return; }
                drain();
            } catch (IOException | ErrnoException e) {
                fail("identity_failed");
            } catch (RuntimeException | LinkageError e) {
                fail("invalid_start");
            }
        });
    }

    void command(String type, Object... fields) {
        byte[] request = json(type, fields);
        IO.post(() -> {
            try {
                if (!closed && (owner != this || Bridge.command(request) != 0)) fail("queue_failed");
            } catch (RuntimeException | LinkageError e) {
                fail("queue_failed");
            } finally {
                Arrays.fill(request, (byte)0);
            }
        });
    }

    private void drain() {
        if (closed || owner != this) return;
        List<JSONObject> batch = new ArrayList<>();
        try {
            for (int n = 0; n < 32 && !closed; n++) {
                byte[] event = Bridge.poll();
                if (event == null) break;
                batch.add(decode(event));
            }
        } catch (Exception | LinkageError e) {
            fail("protocol");
            return;
        }
        // At most one undelivered batch, even while the UI is busy.
        MAIN.post(() -> {
            if (closed) return;
            if (!batch.isEmpty()) listener.events(batch);
            if (!closed) IO.postDelayed(poll, 80);
        });
    }

    private void fail(String reason) {
        MAIN.post(() -> { if (!closed) listener.failed(reason); });
    }

    void close() {
        if (closed) return;
        closed = true;
        IO.removeCallbacks(poll);
        IO.post(() -> {
            if (owner == this) {
                try { Bridge.stop(); }
                catch (LinkageError ignored) { }
                finally { owner = null; }
            }
        });
    }
}
