// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import static org.junit.Assert.*;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.view.View;
import android.view.ViewGroup;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.TextView;

import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.Implementation;
import org.robolectric.annotation.Implements;
import org.robolectric.annotation.LooperMode;
import org.robolectric.annotation.RealObject;
import org.robolectric.annotation.internal.DoNotInstrument;
import org.robolectric.shadow.api.Shadow;
import org.robolectric.shadows.ShadowActivity;
import org.robolectric.shadows.ShadowApplication;
import org.robolectric.util.ReflectionHelpers;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** Exercise the Activity and start JSON with no transport, JNI, adapters or audio. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, instrumentedPackages = "org.manjaro.mobile.chat",
        shadows = {RelayVoiceActivityTest.Offline.class, RelayVoiceActivityTest.NoBridge.class})
@LooperMode(LooperMode.Mode.PAUSED)
@SuppressWarnings("deprecation")
public final class RelayVoiceActivityTest {
    private static final String OPTION = "Allow test calls over relay";
    private static final String PEER_OPTION = "Allow test calls";
    private static final String DIRECT = "Try a direct connection";
    private static final String START = "Start Internet relay";
    private static final String PEER_START = "Start Internet peer mode";
    private static final String MIC = Manifest.permission.RECORD_AUDIO;
    private static final String PEER = "b".repeat(64);
    private static final String TOKEN = "0123456789abcdef";
    private static final String LOCAL = "127.0.0.1";

    @DoNotInstrument
    @Implements(value = Bridge.class, isInAndroidSdk = false)
    public static final class NoBridge {
        @Implementation
        protected static void __staticInitializer__() {
            throw new AssertionError("The offline fixture must never load JNI");
        }
    }

    @DoNotInstrument
    @Implements(value = Session.class, isInAndroidSdk = false)
    public static final class Offline {
        @RealObject private Session session;
        static final List<String> commands = new ArrayList<>();
        static int scans, starts, closes;
        static byte[] request, answer;

        // Leave the real IO handler uninitialized. Escaped jobs must fail closed.
        @Implementation protected static void __staticInitializer__() {}

        @Implementation
        protected static void scan(Context context, Session.Addresses callback) {
            scans++;
            callback.update(Map.of(LOCAL, "Fixture"));
        }

        @Implementation
        protected void start(Context context, Model.Profile profile, String bind) {
            assertEquals(starts, closes);
            assertNull(request);
            starts++;
            request = session.startRequest(profile, "/fixture/" + profile.directory, bind);
        }

        @Implementation
        protected void command(String type, Object... fields) {
            commands.add(type);
            if ("voice_accept".equals(type)) answer = Session.json(type, fields);
        }

        @Implementation protected void close() { closes++; }
    }

    private MainActivity app;

    private static View match(View view, String label) {
        if (view instanceof TextView text && label.contentEquals(text.getText())) return text;
        if (view instanceof ViewGroup group) {
            for (int i = 0; i < group.getChildCount(); i++) {
                View found = match(group.getChildAt(i), label);
                if (found != null) return found;
            }
        }
        return null;
    }

    private View find(String label) {
        return match(app.getWindow().getDecorView(), label);
    }

    private void tap(String label) {
        View button = find(label);
        assertTrue(label, button != null && button.isEnabled() && button.performClick());
    }

    private void consent(boolean direct, boolean voice) {
        String option = direct ? PEER_OPTION : OPTION;
        String start = direct ? PEER_START : START;
        String other = direct ? START : PEER_START;
        assertTrue(find(DIRECT) instanceof CheckBox);
        assertFalse(find(DIRECT).isSaveEnabled());
        assertEquals(direct, ((CheckBox) find(DIRECT)).isChecked());
        assertTrue(find(option) instanceof CheckBox);
        assertFalse(find(option).isSaveEnabled());
        assertEquals(voice, ((CheckBox) find(option)).isChecked());
        assertNull(find(direct ? OPTION : PEER_OPTION));
        assertNotNull(find(start));
        assertNull(find(other));
        assertNotNull(find("This device contacts n0 only when you tap " + start + "."));
        assertNull(find("This device contacts n0 only when you tap " + other + "."));
        assertNull(Offline.request);
        assertEquals(Offline.starts, Offline.closes);
    }

    private void relay() {
        assertNull(find(OPTION));
        assertNull(find(PEER_OPTION));
        assertNull(find(DIRECT));
        tap("Internet relay");
        assertNotNull(find("Internet required"));
        assertNull(find("Nearby hotspot"));
        consent(false, false);
    }

    private void cancelPicker(ActivityController<MainActivity> scene) {
        // Returning from the picker requires fresh consent for both options,
        // even if a detached checkbox gets tapped.
        tap(DIRECT);
        tap(PEER_OPTION);
        consent(true, true);
        CheckBox stale = (CheckBox) find(PEER_OPTION);
        tap("Import QR image");
        var pick = ((ShadowActivity) Shadow.extract(app)).getNextStartedActivityForResult();
        assertNotNull(pick);
        assertEquals(Intent.ACTION_OPEN_DOCUMENT, pick.intent.getAction());
        assertTrue(pick.intent.getBooleanExtra(Intent.EXTRA_LOCAL_ONLY, false));
        scene.pause().stop().restart().start();
        app.onActivityResult(pick.requestCode, Activity.RESULT_CANCELED, null);
        scene.resume().visible();
        consent(false, false);
        assertFalse(stale.isAttachedToWindow());
        stale.setChecked(false);
        stale.performClick();
    }

    private JSONObject start(String button) throws Exception {
        assertNull(Offline.request);
        tap(button);
        assertNull(find(OPTION));
        assertNull(find(PEER_OPTION));
        assertNull(find(DIRECT));
        assertNotNull(find("Cancel"));
        assertNotNull(Offline.request);
        JSONObject request = Session.decode(Offline.request);
        Offline.request = null;
        assertEquals("start", request.get("type"));
        return request;
    }

    private void startRelay(boolean optedIn) throws Exception {
        startInternet(false, optedIn);
    }

    private void startInternet(boolean direct, boolean optedIn) throws Exception {
        consent(direct, optedIn);
        JSONObject request = start(direct ? PEER_START : START);
        assertEquals("/fixture/mm-chat-relay", request.get("dir"));
        assertEquals(direct ? "peer" : "relay", request.get("profile"));
        assertFalse(request.has("voice"));
        assertEquals(optedIn, request.has("relay_voice"));
        if (optedIn) assertEquals(Boolean.TRUE, request.get("relay_voice"));
        assertEquals(optedIn ? 4 : 3, request.length());
    }

    private void ready(String profile, String invite) throws Exception {
        app.events(List.of(new JSONObject().put("type", "ready").put("profile", profile)
                .put("id", "a".repeat(64)).put("relay", "fixture.invalid").put("invite", invite)));
    }

    private void join(boolean direct) throws Exception {
        ready(direct ? "peer" : "relay", direct ? "mmp1.fixture" : "mmr1.fixture");
        assertNotNull(find("Stop"));
        path(PEER, "direct");
        route(null);
        app.events(List.of(new JSONObject().put("type", "incoming").put("peer", PEER)));
        assertNull(find("Call"));
        if (direct)
            assertNotNull(find("Accept only if you trust this person with your public and local IP addresses."));
        path(PEER, "direct");
        route(null);
        tap("IDs match · Accept");
        assertEquals(List.of("accept"), Offline.commands);
        app.events(List.of(new JSONObject().put("type", "connected").put("peer", PEER)));
        assertNotNull(find("Send"));
        assertNull(find("Call"));
        route(direct ? "Checking…" : null);
        if (!direct) {
            path(PEER, "direct");
            route(null);
        }
    }

    private void path(Object peer, Object route) throws Exception {
        app.events(List.of(new JSONObject().put("type", "path").put("peer", peer).put("route", route)));
    }

    private void route(String expected) {
        for (String label : List.of("Checking…", "Direct", "Relay")) {
            assertEquals(label, label.equals(expected), find("Route · " + label) != null);
        }
    }

    private void voice(String state, int call) throws Exception {
        app.events(List.of(new JSONObject().put("type", "voice").put("peer", PEER)
                .put("session", TOKEN).put("state", state)
                .put("call", call).put("muted", false)));
        assertNotNull(find("Send"));
    }

    private void quiet() {
        assertNull(((ShadowActivity) Shadow.extract(app)).getLastRequestedPermission());
        assertFalse(SyntheticVoice.active());
        assertEquals(0, SyntheticVoice.opens());
    }

    private void changeChoice(String control) {
        View stale = find(START);
        ViewGroup slot = (ViewGroup) stale.getParent();
        tap(control);
        assertNull(stale.getParent());
        // Exercise the captured choices, even if a queued click reaches a
        // reattached view. Only a fresh Start can authorize the changed share.
        slot.addView(stale);
        try {
            assertTrue(stale.isAttachedToWindow() && stale.performClick());
            assertNull(Offline.request);
            assertEquals(Offline.starts, Offline.closes);
        } finally {
            slot.removeView(stale);
        }
    }

    private void peerMode(ActivityController<MainActivity> scene) throws Exception {
        // Checks are independent and never trigger a start. Switching to LAN
        // discards both, even when no endpoint has yet been started.
        relay();
        changeChoice(OPTION);
        consent(false, true);
        changeChoice(DIRECT);
        consent(true, true);
        tap(DIRECT);
        consent(false, true);
        tap(DIRECT);
        tap("Local network");
        relay();
        // Matching the selected profile AND its invite prefix is mandatory.
        tap(DIRECT);
        startInternet(true, false);
        ready("relay", "mmr1.fixture");
        relay();
        tap(DIRECT);
        startInternet(true, false);
        ready("peer", "mmr1.fixture");
        relay();
        startRelay(false);
        ready("peer", "mmp1.fixture");
        relay();
        startRelay(false);
        ready("relay", "mmp1.fixture");
        relay();

        tap(DIRECT);
        startInternet(true, false);
        join(true);
        voice("ready", 0);
        assertNull(find("Call"));
        voice("ringing", 2);
        assertNull(find("Answer"));
        quiet();
        EditText draft = ReflectionHelpers.getField(app, "editor");
        draft.setText("Unsent draft");
        path(PEER, "direct");
        route("Direct");
        for (Object other : new Object[] {"c".repeat(64), 7, null}) {
            path(other, "relay");
            route("Direct");
        }
        for (Object unknown : new Object[] {"checking", "unknown", 7, null}) {
            path(PEER, unknown);
            route("Checking…");
            path(PEER, "relay");
            route("Relay");
        }
        assertSame(draft, ReflectionHelpers.getField(app, "editor"));
        assertEquals("Unsent draft", draft.getText().toString());
        assertTrue(find("Send").isEnabled());
        assertEquals(List.of("accept"), Offline.commands);
        app.events(List.of(new JSONObject().put("type", "disconnected").put("reason", "closed")));
        route(null);
        path(PEER, "direct");
        route(null);
        tap("Stop");
        Offline.commands.clear();

        // Both choices must survive into the same start. Updating the route
        // while ringing must preserve the current controls and never answer.
        relay();
        tap(DIRECT);
        tap(PEER_OPTION);
        startInternet(true, true);
        join(true);
        voice("ready", 0);
        assertTrue(find("Call").isEnabled());
        voice("ringing", 2);
        View answer = find("Answer");
        assertNotNull(answer);
        path(PEER, "relay");
        route("Relay");
        path(PEER, "direct");
        route("Direct");
        assertSame(answer, find("Answer"));
        quiet();
        tap("Decline");
        assertEquals(List.of("accept", "voice_end"), Offline.commands);
        voice("ended", 2);
        scene.pause().stop().restart().start().resume().visible();
        Offline.commands.clear();
        route(null);
        quiet();
    }

    private void staleAnswer(ShadowApplication permissions) throws Exception {
        voice("ringing", 2);
        View stale = find("Answer");
        assertNotNull(stale);
        voice("ended", 2);
        voice("ready", 0);
        voice("ringing", 4);
        View current = find("Answer"), decline = find("Decline");
        assertNotNull(current);
        assertNotNull(decline);
        assertNotSame(stale, current);
        assertNull(stale.getParent());

        // ViewKit already ignores detached views. Reattach the old button so
        // its original listener runs and must reject the replacement ring.
        ViewGroup row = (ViewGroup) current.getParent();
        row.addView(stale);
        try {
            for (boolean granted : new boolean[] {false, true}) {
                if (granted) permissions.grantPermissions(MIC);
                assertEquals(granted ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED,
                        app.checkSelfPermission(MIC));
                assertTrue(stale.isAttachedToWindow());
                assertTrue(stale.performClick());
                quiet();
                assertEquals(List.of("accept"), Offline.commands);
                assertNull(Offline.answer);
                assertSame(current, find("Answer"));
                assertSame(decline, find("Decline"));
                assertNull(find("Cancel call"));
            }
        } finally {
            row.removeView(stale);
        }
        assertTrue(current.isEnabled() && current.performClick());
        assertEquals(List.of("accept", "voice_accept"), Offline.commands);
        JSONObject answer = Session.decode(Offline.answer);
        assertEquals(TOKEN, answer.get("session"));
        assertEquals(4, answer.get("call"));
        assertNotNull(find("Cancel call"));
        quiet();
        voice("ended", 4);
        voice("ready", 0);
        permissions.denyPermissions(MIC);
        Offline.commands.clear();
    }

    @Test
    public void relayConsent() throws Exception {
        try (ActivityController<MainActivity> scene =
                Robolectric.buildActivity(MainActivity.class).setup()) {
            app = scene.get();
            assertEquals(1, Offline.scans);
            ShadowApplication permissions = Shadow.extract(app.getApplication());

            // A pre-existing Android mic grant cannot opt a text share into calls.
            permissions.grantPermissions(MIC);
            assertEquals(PackageManager.PERMISSION_GRANTED, app.checkSelfPermission(MIC));
            peerMode(scene);
            relay();
            startRelay(false);
            join(false);
            voice("ready", 0);
            assertNull(find("Call"));
            voice("ringing", 2);
            assertNull(find("Answer"));
            assertNull(find("Decline"));
            assertEquals(List.of("accept"), Offline.commands);
            quiet();
            tap("End chat");
            app.events(List.of(new JSONObject().put("type", "disconnected").put("reason", "closed")));
            tap("Stop");
            assertEquals(List.of("accept", "disconnect"), Offline.commands);
            Offline.commands.clear();

            // Explicit opt-out, profile changes and a cancelled start all discard consent.
            relay();
            tap(OPTION);
            consent(false, true);
            tap(OPTION);
            startRelay(false);
            tap("Cancel");
            relay();
            tap(OPTION);
            tap("Local network");
            assertNull(find(OPTION));
            tap("Internet relay");
            consent(false, false);
            tap("Local network");
            JSONObject direct = start("Start sharing");
            assertEquals("/fixture/mm-chat", direct.get("dir"));
            assertEquals(LOCAL, direct.get("bind"));
            assertEquals(0, direct.get("port"));
            assertEquals(Boolean.TRUE, direct.get("voice"));
            assertFalse(direct.has("relay_voice"));
            assertEquals(5, direct.length());
            tap("Cancel");
            relay();
            tap(OPTION);
            startRelay(true);
            tap("Cancel");
            relay();
            tap(OPTION);
            consent(false, true);
            // Taking the Activity off screen before Start must also forget the check.
            scene.pause().stop().restart().start().resume().visible();
            relay();
            if (QrFeature.ENABLED) {
                cancelPicker(scene);
                startRelay(false);
                tap("Cancel");
                relay();
            }
            quiet();

            // Opting in only negotiates voice. A ring still needs an explicit answer,
            // and the first outgoing call still requires a separate mic decision.
            permissions.denyPermissions(MIC);
            assertEquals(PackageManager.PERMISSION_DENIED, app.checkSelfPermission(MIC));
            tap(OPTION);
            startRelay(true);
            join(false);
            voice("ready", 0);
            assertTrue(find("Call").isEnabled());
            staleAnswer(permissions);
            voice("ringing", 6);
            assertNotNull(find("Answer"));
            quiet();
            tap("Decline");
            assertEquals(List.of("voice_end"), Offline.commands);
            voice("ended", 6);
            voice("ready", 0);
            quiet();
            tap("Call");
            var prompt = ((ShadowActivity) Shadow.extract(app)).getLastRequestedPermission();
            assertNotNull(prompt);
            assertArrayEquals(new String[] {MIC}, prompt.requestedPermissions);
            app.onRequestPermissionsResult(prompt.requestCode, prompt.requestedPermissions,
                    new int[] {PackageManager.PERMISSION_DENIED});
            assertNotNull(find("No mic access. Check app permissions."));
            assertEquals(List.of("voice_end"), Offline.commands);
            assertEquals(0, SyntheticVoice.opens());

            // A later settings grant alone cannot retry the denied action.
            scene.pause();
            permissions.grantPermissions(MIC);
            scene.resume();
            assertNull(find("No mic access. Check app permissions."));
            assertEquals(List.of("voice_end"), Offline.commands);
            tap("Call");
            assertEquals(List.of("voice_end", "voice_call"), Offline.commands);
            voice("dialing", 1);
            tap("Cancel call");
            assertEquals(List.of("voice_end", "voice_call", "voice_end"), Offline.commands);
            voice("ended", 1);
            tap("End chat");
            app.events(List.of(new JSONObject().put("type", "disconnected").put("reason", "closed")));
            tap("Stop");
            relay();
            tap(OPTION);
            startRelay(true);
            scene.pause().stop().restart().start().resume().visible();
            relay();
            startRelay(false);
            tap("Cancel");
            assertEquals(Offline.starts, Offline.closes);
            assertEquals(0, SyntheticVoice.opens());
        }
    }
}
