// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import static org.junit.Assert.*;

import android.Manifest;
import android.content.pm.PackageManager;
import android.widget.EditText;

import org.robolectric.shadow.api.Shadow;
import org.robolectric.shadows.ShadowActivity;
import org.robolectric.shadows.ShadowApplication;
import org.robolectric.shadows.ShadowLooper;

import java.io.InputStream;
import java.io.OutputStream;
import java.util.concurrent.TimeUnit;

/** The test JVM substitutes synthetic PCM for both microphone and speaker. */
@SuppressWarnings("deprecation")
public final class VoiceActivityTest extends LocalActivityTest {
    private static final String RECORD = Manifest.permission.RECORD_AUDIO;
    private final boolean promptGrant = Boolean.getBoolean("voice.promptGrant");

    private void prompt(String button, boolean allow) throws Exception {
        ShadowApplication permissions = Shadow.extract(app.getApplication());
        permissions.denyPermissions(RECORD);
        tap(button);
        ShadowActivity window = Shadow.extract(app);
        var prompt = window.getLastRequestedPermission();
        assertNotNull(prompt);
        assertArrayEquals(new String[] {RECORD}, prompt.requestedPermissions);
        assertFalse(SyntheticVoice.active());
        assertEquals(PackageManager.PERMISSION_DENIED, app.checkSelfPermission(RECORD));
        if (allow) permissions.grantPermissions(RECORD);
        int result = allow ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
        assertEquals(result, app.checkSelfPermission(RECORD));
        app.onRequestPermissionsResult(
                prompt.requestCode, prompt.requestedPermissions, new int[] {result});
        if (!allow) assertNotNull(find("No mic access. Check app permissions."));
    }

    private static void pump(int millis) throws Exception {
        long end = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(millis);
        while (System.nanoTime() < end) {
            Thread.sleep(10);
            ShadowLooper.idleMainLooper(10, TimeUnit.MILLISECONDS);
        }
    }

    @Override
    void beforeMessages(InputStream from, OutputStream to, boolean caller) throws Exception {
        tickUntil("voice negotiation", () -> find("Call") != null && find("Call").isEnabled());
        int previous = SyntheticVoice.opens();
        assertEquals(previous, SyntheticVoice.closes());
        assertFalse(SyntheticVoice.active());
        if (!caller) {
            assertEquals(0, previous);
            assertNull(((ShadowActivity) Shadow.extract(app)).getLastRequestedPermission());
            if (!promptGrant) {
                prompt("Call", false);
                tickUntil("denial", () -> find("Call") != null && find("Call").isEnabled());
                assertEquals(0, SyntheticVoice.opens());
                System.out.println("mic denied");
            }
        }
        barrier(from, to, 6);
        if (caller) {
            // No idle cycle between taps. The native call ID has not yet
            // reached the UI. Cancelling must preserve this conversation.
            EditText draft = widget(app.getWindow().getDecorView(), EditText.class);
            draft.setText("Keep this draft");
            tap("Call");
            assertTrue(find("Cancel call").performClick());
            tickUntil("quick cancel", () -> find("Call") != null && find("Call").isEnabled());
            assertTrue(find("Send").isEnabled());
            assertEquals("Keep this draft", draft.getText().toString());
            assertEquals(previous, SyntheticVoice.opens());
            draft.setText("");
            barrier(from, to, 13);
            barrier(from, to, 14);
            System.out.println("quick cancel");
        }
        if (caller) tap("Call");
        else tap("Decline");
        tickUntil("declined call", () -> find("Call") != null && find("Call").isEnabled());
        assertEquals(previous, SyntheticVoice.opens());
        assertFalse(SyntheticVoice.active());
        System.out.println("declined call");
        barrier(from, to, 7);
        int start = SyntheticVoice.matched();
        if (caller) {
            tap("Call");
        } else if (promptGrant) {
            prompt("Answer", true);
            System.out.println("mic granted");
        } else {
            // A simulated settings grant alone must never answer a call.
            tickUntil("second ring", () -> find("Answer") != null);
            ShadowApplication permissions = Shadow.extract(app.getApplication());
            permissions.grantPermissions(RECORD);
            assertEquals(PackageManager.PERMISSION_GRANTED, app.checkSelfPermission(RECORD));
            assertFalse(SyntheticVoice.active());
            tap("Answer");
        }
        tickUntil("active call", () -> {
            assertNull(find("No mic access. Check app permissions."));
            assertNull(find("Audio interrupted. Call ended."));
            assertNull(find("Voice unavailable · Text chat is open"));
            assertNotNull(find("Send"));
            return find("Mute") != null;
        });
        tickUntil("recording", SyntheticVoice::recording);
        assertEquals(previous + 1, SyntheticVoice.opens());
        System.out.println("audio started");
        barrier(from, to, 8);
        pump(1200);
        assertTrue(SyntheticVoice.matched() >= start + 10);
        assertEquals(0, SyntheticVoice.mismatched());
        System.out.println("audio matched");
        if (caller) {
            tap("Mute");
            tickUntil("mute", () -> find("Unmute") != null && !SyntheticVoice.recording());
        }
        barrier(from, to, 9);
        pump(400);
        int muted = SyntheticVoice.matched(), sent = SyntheticVoice.captured();
        pump(600);
        if (caller) {
            assertEquals(sent, SyntheticVoice.captured());
            assertTrue(SyntheticVoice.matched() >= muted + 4);
        } else {
            assertEquals(muted, SyntheticVoice.matched());
            assertTrue(SyntheticVoice.captured() >= sent + 4);
        }
        System.out.println("audio muted");
        barrier(from, to, 10);
        if (caller) {
            tap("Unmute");
            tickUntil("unmute", () -> find("Mute") != null && SyntheticVoice.recording());
        }
        barrier(from, to, 11);
        int resumed = SyntheticVoice.matched();
        pump(800);
        assertTrue(SyntheticVoice.matched() >= resumed + 6);
        assertEquals(0, SyntheticVoice.mismatched());
        assertTrue(SyntheticVoice.active());
        System.out.println("audio resumed");
    }

    @Override
    void afterMessages(InputStream from, OutputStream to, boolean caller) throws Exception {
        assertTrue(SyntheticVoice.active());
        assertEquals(0, SyntheticVoice.mismatched());
        if (!caller) tap("End call");
        tickUntil("call ended", () -> find("Call") != null && !SyntheticVoice.active());
        assertEquals(SyntheticVoice.opens(), SyntheticVoice.closes());
        assertNotNull(find("Send"));
        barrier(from, to, 12);
        System.out.println("audio ended");
    }
}
