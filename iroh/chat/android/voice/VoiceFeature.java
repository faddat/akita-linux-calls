// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.Manifest;
import android.content.pm.PackageManager;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.View;
import android.widget.LinearLayout;
import android.widget.TextView;
import org.json.JSONException;
import org.json.JSONObject;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;
import static org.manjaro.mobile.chat.VoiceState.Command;
import static org.manjaro.mobile.chat.VoiceState.Stage;

/** Foreground-only consent and controls, separate from the message history. */
final class VoiceFeature {
    static final boolean ENABLED = true;
    private static final String MIC = Manifest.permission.RECORD_AUDIO;
    private static final String DENIED = "No mic access. Check app permissions.";
    private static final String INTERRUPTED = "Audio interrupted. Call ended.";
    private final Handler main = new Handler(Looper.getMainLooper());
    private final Runnable check = this::check;
    private MainActivity activity;
    private Model model;
    private Session session;
    private VoiceState state;
    private VoiceAudio audio;
    private ViewKit ui;
    private LinearLayout panel;
    private TextView quiet;
    private boolean resumed;
    private int deferred;
    private long controls;
    private long deadline;
    private String hint = "";

    static Object[] startFields(Model.Profile profile, String path, String bind, boolean relayVoice) {
        return VoiceState.startFields(profile, path, bind, relayVoice);
    }

    void link(MainActivity activity, Model model, Session session) {
        clear();
        if (!VoiceState.enabled(model.profile, session.relayVoice)) return;
        this.activity = activity;
        this.model = model;
        this.session = session;
        state = new VoiceState(model.peer);
    }

    void clear() {
        ++controls;
        closeAudio();
        main.removeCallbacks(check);
        if (panel != null) {
            panel.setKeepScreenOn(false);
            panel.removeAllViews();
        }
        if (session != null) session.voicePolling(false);
        state = null;
        activity = null;
        session = null;
        model = null;
        ui = null;
        panel = null;
        quiet = null;
        deferred = 0;
        hint = "";
    }

    void mount(ViewKit view) {
        if (state == null) return;
        ui = view;
        panel = ui.add(ui.page, ui.row(), 8);
        panel.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        quiet = ui.add(ui.page, ui.label("No incoming audio · They may be muted.", 13, ViewKit.MUTED, false), 4);
        quiet.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        quiet.setVisibility(View.GONE);
        render();
    }

    private boolean visible() {
        return resumed && state != null && model.phase == Model.Phase.CHAT && !activity.isFinishing();
    }

    private boolean permissionGranted() {
        return activity.checkSelfPermission(MIC) == PackageManager.PERMISSION_GRANTED;
    }

    void resume() {
        resumed = true;
        int request = deferred;
        deferred = 0;
        if (!visible()) return;
        if (state.waitingPermission(request)) {
            finishRequest(request, true);
            return;
        }
        // A grant in settings clears the old warning, never retries a call.
        if (DENIED.equals(hint) && permissionGranted()) hint = "";
        render();
    }

    void pause() {
        resumed = false;
        ++controls;
        // A runtime permission sheet can pause this Activity. Neither of
        // these states permits capture. A full onStop always clears both.
        if (state != null && state.stage != Stage.ASK_ANSWER && state.stage != Stage.ENDING
                && (state.call > 0 || state.stage == Stage.REQUESTED))
            end("");
    }

    private void ask(boolean answer) {
        if (!visible()) return;
        int request = state.ask(answer);
        if (request == 0) return;
        hint = "";
        if (permissionGranted()) {
            finishRequest(request, true);
            return;
        }
        refresh();
        try {
            activity.requestPermissions(new String[]{MIC}, request);
        } catch (RuntimeException unavailable) {
            finishRequest(request, false);
        }
    }

    void permission(int request, String[] names, int[] results) {
        if (state == null || !state.waitingPermission(request)) return;
        boolean granted = names != null && names.length == 1 && MIC.equals(names[0])
                && results != null && results.length == 1 && results[0] == PackageManager.PERMISSION_GRANTED;
        if (granted && !resumed) deferred = request;
        else finishRequest(request, granted);
    }

    private void finishRequest(int request, boolean granted) {
        if (state == null || !state.waitingPermission(request)) return;
        granted = granted && visible() && permissionGranted();
        if (!granted) hint = DENIED;
        dispatch(state.permission(request, granted));
    }

    private void closeAudio() {
        if (audio != null) audio.close();
        audio = null;
        if (quiet != null) quiet.setVisibility(View.GONE);
    }

    private void end(String message) {
        closeAudio();
        if (!message.isEmpty()) hint = message;
        dispatch(state.end());
    }

    private void dispatch(Command command) {
        switch (command) {
            case CALL: session.command("voice_call", "session", state.session); break;
            case ACCEPT: session.command("voice_accept", "session", state.session, "call", state.call); break;
            case END: session.command("voice_end", "session", state.session, "call", state.call); break;
            case MUTE: case UNMUTE:
                audio.mute(true);
                session.command("voice_mute", "session", state.session, "call", state.call,
                        "muted", command == Command.MUTE);
                break;
            case NONE: break;
        }
        refresh();
    }

    private void openAudio() {
        // Capture immutable destination values. Neither a new call nor a new
        // Activity can inherit frames or interruption callbacks from this one.
        Session target = session;
        String token = state.session;
        int id = state.call;
        VoiceAudio.Sink sink = new VoiceAudio.Sink() {
            @Override public void capture(VoiceAudio source, String data, long generation) {
                byte[] frame = Session.json("voice_frame", "session", token, "call", id, "data", data);
                target.frame(frame, send -> source.sendIfCurrent(generation, send));
            }
            @Override public void failed(VoiceAudio source) {
                main.post(() -> { if (source == audio) end(INTERRUPTED); });
            }
        };
        audio = new VoiceAudio(new VoiceDevice(activity), sink, state.muted);
        audio.start();
    }

    private void refresh() {
        main.removeCallbacks(check);
        if (!state.waitingPermission(deferred)) deferred = 0;
        if (state.stage != Stage.ACTIVE) closeAudio();
        else if (!visible() || !permissionGranted()) { end(INTERRUPTED); return; }
        else if (audio == null) openAudio();
        else audio.mute(state.muted);

        int timeout = state.timeoutMillis();
        session.voicePolling(timeout >= 0);
        deadline = timeout > 0 ? SystemClock.elapsedRealtime() + timeout : 0;
        if (timeout >= 0) main.postDelayed(check, 200);
        render();
    }

    private void check() {
        if (state == null) return;
        if (deadline != 0 && SystemClock.elapsedRealtime() >= deadline) {
            if (state.stage == Stage.DIALING || state.stage == Stage.RINGING
                    || state.stage == Stage.ASK_CALL || state.stage == Stage.ASK_ANSWER)
                end("Call expired.");
            else activity.failed("voice_stopped");
            return;
        }
        if (state.stage == Stage.ACTIVE || state.stage == Stage.REQUESTED
                || state.stage == Stage.DIALING || state.stage == Stage.ACCEPTING) {
            if (!visible() || !permissionGranted()) { end(INTERRUPTED); return; }
            if (audio != null) {
                long now = System.nanoTime();
                audio.pulse(now);
                if (quiet != null) quiet.setVisibility(audio.missingAudio(now)
                        ? View.VISIBLE : View.GONE);
            }
        }
        main.postDelayed(check, 200);
    }

    boolean failedControl(String code) {
        return state != null && ("invalid_command".equals(code) || "busy".equals(code));
    }

    private static String string(JSONObject event, String key) throws JSONException {
        Object value = event.get(key);
        if (!(value instanceof String)) throw new JSONException("voice");
        return (String)value;
    }

    void control(JSONObject event) throws JSONException {
        if (state == null) return;
        Object call = event.get("call"), muted = event.get("muted");
        if (!(call instanceof Integer) || !(muted instanceof Boolean)) throw new JSONException("voice");
        if (!state.control(string(event, "peer"), string(event, "session"), string(event, "state"),
                (Integer)call, (Boolean)muted)) return;
        if (state.stage == Stage.RINGING) hint = "";
        dispatch(state.afterControl());
    }

    void frame(JSONObject event, long polled) {
        if (audio == null || !visible()) return;
        Object token = event.opt("session"), call = event.opt("call");
        Object seq = event.opt("seq"), data = event.opt("data");
        if (token instanceof String && call instanceof Integer && state.playing((String)token, (Integer)call)
                && (seq instanceof Integer || seq instanceof Long) && data instanceof String
                && audio.play(((Number)seq).longValue(), (String)data, polled) && quiet != null)
            quiet.setVisibility(View.GONE);
    }

    private void action(String text, boolean primary, Runnable run) {
        // Even a repeated READY or ACTIVE stage needs a fresh tap. A queued
        // button from an earlier draw may still be attached or reattached.
        long generation = controls;
        Session target = session;
        VoiceState owner = state;
        Stage stage = state.stage;
        int call = state.call;
        ui.add(panel, ui.button(text, primary, v -> {
            if (!visible() || generation != controls || v.getParent() != panel
                    || target != session || owner != state || stage != state.stage || call != state.call)
                return;
            if (stage == Stage.ACTIVE && !permissionGranted()) { end(INTERRUPTED); return; }
            run.run();
        }), WRAP_CONTENT, WRAP_CONTENT, 0, 0, 6);
    }

    private void status(String text, boolean live) {
        ui.add(panel, ui.label(text, 14, live ? ViewKit.JADE : ViewKit.MUTED, true),
                0, WRAP_CONTENT, 1, 0, 0);
    }

    private void render() {
        if (panel == null) return;
        ++controls;
        panel.setKeepScreenOn(state.stage == Stage.ACTIVE);
        panel.removeAllViews();
        switch (state.stage) {
            case WAIT: status("Checking voice support…", false); break;
            case OFF: status("Voice unavailable · Text chat is open", false); break;
            case READY:
                status(hint.isEmpty() ? "Call uses your mic when answered." : hint, false);
                action("Call", true, () -> ask(false));
                break;
            case RINGING:
                status("Incoming call · Answer uses your mic.", true);
                action("Answer", true, () -> ask(true));
                action("Decline", false, () -> end(""));
                break;
            case ASK_CALL: case ASK_ANSWER: case REQUESTED: case DIALING: case ACCEPTING:
                status(state.stage == Stage.ASK_CALL || state.stage == Stage.ASK_ANSWER
                        ? "Waiting for mic access…" : state.stage == Stage.ACCEPTING
                        ? "Answering…" : "Calling…", true);
                action("Cancel call", false, () -> end(""));
                break;
            case ACTIVE:
                status(state.muted ? "Mic muted" : "Mic on", true);
                if (!state.mutePending)
                    action(state.muted ? "Unmute" : "Mute", false, () -> dispatch(state.toggle()));
                action("End call", true, () -> end(""));
                break;
            case CANCELLING: status("Cancelling call…", false); break;
            case ENDING: status("Ending call…", false); break;
        }
    }
}
