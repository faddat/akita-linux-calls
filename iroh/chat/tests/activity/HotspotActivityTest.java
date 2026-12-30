// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import static org.junit.Assert.*;

import android.Manifest;
import android.app.Dialog;
import android.content.Context;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.drawable.BitmapDrawable;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.ImageView;
import android.widget.TextView;

import com.google.zxing.BinaryBitmap;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.Implementation;
import org.robolectric.annotation.Implements;
import org.robolectric.annotation.LooperMode;
import org.robolectric.shadow.api.Shadow;
import org.robolectric.shadows.ShadowActivity;
import org.robolectric.shadows.ShadowApplication;
import org.robolectric.shadows.ShadowDialog;
import org.robolectric.shadows.ShadowLooper;
import org.robolectric.util.ReflectionHelpers;

import java.util.Map;
import java.util.concurrent.TimeUnit;
import java.util.function.Consumer;

/** No Android Wi-Fi request, host adapter inspection, JNI or chat peer. */
@RunWith(RobolectricTestRunner.class)
@Config(sdk = 35, instrumentedPackages = "org.manjaro.mobile.chat",
        shadows = {HotspotActivityTest.TestNetworks.class, HotspotActivityTest.Start.class})
@LooperMode(LooperMode.Mode.PAUSED)
@SuppressWarnings("deprecation")
public class HotspotActivityTest {
    private static final String NEARBY = Manifest.permission.NEARBY_WIFI_DEVICES;
    private static final String NAME = "SyntheticWifi", PASSWORD = "FixtureOnly123";
    private static final String IP = "192.168.43.1", STATION = "192.168.2.5";
    private static final Map<String, String> BEFORE = Map.of(STATION, "wlan0");
    private static final Map<String, String> ACTIVE = Map.of(STATION, "wlan0", IP, "ap0");

    @Implements(value = Networks.class, isInAndroidSdk = false)
    public static final class TestNetworks {
        @Implementation
        protected static Map<String, String> current(Context context) {
            return Map.of("127.0.0.1", "Fixture");
        }
    }

    // Record the handoff from the hotspot panel without opening any transport.
    @Implements(value = Session.class, isInAndroidSdk = false)
    public static final class Start {
        private static int count;
        @Implementation
        protected void start(Context context, Model.Profile profile, String bind) {
            assertEquals(Model.Profile.LAN, profile);
            assertEquals(IP, bind);
            count++;
        }
    }

    private static final class TestLease implements HotspotDriver.Lease {
        int closes;
        public String name() { return NAME; }
        public String password() { return PASSWORD; }
        public String security() { return "WPA2"; }
        public void close() { closes++; }
    }

    private static final class Driver extends HotspotDriver {
        Listener pending;

        @Override void request(Context context, Listener target) {
            assertNull(pending);
            pending = target;
        }

        TestLease started() {
            assertNotNull(pending);
            TestLease lease = new TestLease();
            Listener callback = pending;
            pending = null;
            callback.started(lease);
            idle(0);
            return lease;
        }
    }

    private final Driver driver = new Driver();
    private Map<String, String> links = BEFORE;
    private Consumer<Map<String, String>> delayed;
    private boolean hold;
    private int scans;
    private MainActivity app;
    private ShadowApplication permissions;

    private void snapshot(Consumer<Map<String, String>> done) {
        scans++;
        if (hold) delayed = done;
        else done.accept(links);
    }

    static void idle(long millis) {
        ShadowLooper.idleMainLooper(millis, TimeUnit.MILLISECONDS);
    }

    private static View match(View root, String text) {
        if (root instanceof TextView t && t.getText().toString().contains(text)) return t;
        if (root instanceof ViewGroup group) {
            for (int i = 0; i < group.getChildCount(); i++) {
                View found = match(group.getChildAt(i), text);
                if (found != null) return found;
            }
        }
        return null;
    }

    View find(String text) { return match(app.getWindow().getDecorView(), text); }

    void tap(String label) {
        View button = find(label);
        assertTrue(label, button != null && button.isEnabled() && button.performClick());
        idle(0);
    }

    private void create() {
        links = BEFORE;
        tap("Nearby hotspot");
        assertNull(find("Internet relay"));
        assertNull(find("Try a direct connection"));
        assertNull(find("Start Internet peer mode"));
        assertNull(find("Allow test calls")); // Substring lookup excludes both voice labels.
        assertNotNull(find("Stop"));
        assertNull(driver.pending);
        if (scans == 0) assertNull(((ShadowActivity) Shadow.extract(app)).getLastRequestedPermission());
        tap("Create hotspot");
    }

    private void permission(ActivityController<MainActivity> scene, boolean allow) throws Exception {
        app = scene.get();
        ReflectionHelpers.setField(app, "hotspot", new HotspotFeature(driver, this::snapshot));
        permissions = Shadow.extract(app.getApplication());
        permissions.denyPermissions(NEARBY);
        scene.start().resume().visible();
        // Wait for the asynchronous LAN scan, which must use the synthetic adapter.
        for (int i = 0; i < 200 && find("Fixture") == null; i++) {
            Thread.sleep(5);
            idle(5);
        }
        assertNotNull(find("Fixture"));
        tap("Internet relay");
        assertNull(find("Nearby hotspot"));
        tap("Try a direct connection");
        assertNotNull(find("Start Internet peer mode"));
        assertNull(find("Start Internet relay"));
        assertNull(find("Nearby hotspot"));
        tap("Local network");
        assertNull(find("Try a direct connection"));
        ShadowActivity activity = Shadow.extract(app);
        create();
        var prompt = activity.getLastRequestedPermission();
        assertNotNull(prompt);
        assertEquals(HotspotFeature.PERMISSION + (allow ? 1 : 0), prompt.requestCode);
        assertArrayEquals(new String[] {NEARBY}, prompt.requestedPermissions);
        assertNull(driver.pending);
        assertEquals(0, scans);
        scene.pause();
        if (allow) {
            // Ignore a late denial from the previous Activity's request.
            app.onRequestPermissionsResult(HotspotFeature.PERMISSION, prompt.requestedPermissions,
                    new int[] {PackageManager.PERMISSION_DENIED});
            permissions.grantPermissions(NEARBY);
        }
        int result = allow ? PackageManager.PERMISSION_GRANTED : PackageManager.PERMISSION_DENIED;
        app.onRequestPermissionsResult(prompt.requestCode, prompt.requestedPermissions, new int[] {result});
        assertNull(driver.pending);
        scene.resume().visible();
        idle(0);
        assertEquals(allow, driver.pending != null);
        assertEquals(allow, scans > 0);
    }

    private void ready() {
        assertNotNull(find("ap0   " + IP));
        assertNull(find(STATION));
        assertTrue(find(NAME) == null && find(PASSWORD) == null);
        assertNull(find("Internet relay"));
        assertTrue(find("Start sharing").isEnabled());
        assertNull(ReflectionHelpers.getField(app, "session"));
    }

    private static Bitmap qr(View view) {
        if (view instanceof ImageView v && "Private Wi-Fi network QR code".equals(v.getContentDescription())
                && v.getDrawable() instanceof BitmapDrawable d)
            return d.getBitmap();
        if (view instanceof ViewGroup group) {
            for (int i = 0; i < group.getChildCount(); i++) {
                Bitmap result = qr(group.getChildAt(i));
                if (result != null) return result;
            }
        }
        return null;
    }

    private Dialog details() throws Exception {
        tap("Show Wi-Fi details");
        Dialog dialog = ShadowDialog.getLatestDialog();
        assertTrue(dialog.isShowing());
        assertTrue((dialog.getWindow().getAttributes().flags & WindowManager.LayoutParams.FLAG_SECURE) != 0);
        View root = dialog.getWindow().getDecorView();
        assertTrue(match(root, NAME) != null && match(root, PASSWORD) != null);
        Bitmap image = qr(root);
        assertNotNull(image);
        int w = image.getWidth(), h = image.getHeight();
        int[] pixels = new int[w * h];
        image.getPixels(pixels, 0, w, 0, 0, w, h);
        var binary = new BinaryBitmap(new HybridBinarizer(new RGBLuminanceSource(w, h, pixels)));
        String payload = new QRCodeReader().decode(binary).getText();
        assertTrue(payload.equals("WIFI:T:WPA;S:" + NAME + ";P:" + PASSWORD + ";;"));
        return dialog;
    }

    private void home() {
        assertNotNull(find("Nearby hotspot"));
        assertNotNull(find("Internet relay"));
        assertNull(find("Show Wi-Fi details"));
        assertTrue(find(NAME) == null && find(PASSWORD) == null);
        assertNull(ReflectionHelpers.getField(app, "session"));
    }

    void scanner(ActivityController<MainActivity> scene) throws Exception {
        assertNull(find("Scan friend’s QR"));
    }

    void stopped() {}

    @Test public void hotspot() throws Exception {
        // Directly simulating a permission result leaves Android's own request flag set.
        // Give denial and grant their own Activity, one mock prompt apiece.
        try (var scene = Robolectric.buildActivity(MainActivity.class).create()) {
            permission(scene, false);
            home();
        }
        try (var scene = Robolectric.buildActivity(MainActivity.class).create()) {
            permission(scene, true);
            TestLease active = driver.started();
            assertTrue(find("Start sharing") == null || !find("Start sharing").isEnabled());
            links = ACTIVE;
            idle(2500);
            ready();
            Dialog dialog = details();
            View sheet = dialog.getWindow().getDecorView();
            assertTrue(match(sheet, "Hide").performClick());
            idle(0);
            assertFalse(dialog.isShowing());
            assertTrue(match(sheet, NAME) == null && match(sheet, PASSWORD) == null && qr(sheet) == null);
            dialog = details();
            scene.pause();
            assertFalse(dialog.isShowing());
            scene.resume().visible();
            ready();

            // A second tap is necessary to open a chat. Only accept the exact
            // interface and address the user just saw, even on a slow check.
            hold = true;
            tap("Start sharing");
            assertEquals(0, Start.count);
            assertNull(ReflectionHelpers.getField(app, "session"));
            hold = false;
            delayed.accept(ACTIVE);
            idle(0);
            assertEquals(1, Start.count);
            assertNotNull(ReflectionHelpers.getField(app, "session"));
            assertNotNull(find(IP));
            assertNull(find("Internet relay"));
            app.events(java.util.List.of(new org.json.JSONObject()
                    .put("type", "ready").put("id", "ab".repeat(32))
                    .put("addr", IP + ":43341").put("invite", "fixture")));
            assertNotNull(find("Invite a friend"));
            assertNotNull(find("Show Wi-Fi details"));
            assertNull(find(PASSWORD));
            scanner(scene);

            // The same address reassigned to another adapter is no longer trusted.
            links = Map.of(STATION, "wlan0", IP, "ap1");
            idle(2500);
            assertEquals(1, active.closes);
            home();
            stopped();

            // Stop first while obtaining the baseline, then while waiting on Android.
            hold = true;
            create();
            assertNotNull(delayed);
            tap("Stop");
            hold = false;
            delayed.accept(BEFORE);
            idle(0);
            assertNull(driver.pending);
            home();

            create();
            tap("Stop");
            assertEquals(1, driver.started().closes);
            home();

            create();
            TestLease waiting = driver.started();
            idle(21000);
            assertEquals(1, waiting.closes);
            home();

            create();
            links = ACTIVE;
            TestLease recheck = driver.started();
            ready();
            links = BEFORE;
            tap("Start sharing");
            assertEquals(1, Start.count);
            assertEquals(1, recheck.closes);
            home();

            create();
            links = ACTIVE;
            TestLease expiry = driver.started();
            ready();
            Dialog timed = details();
            idle(46000);
            assertFalse(timed.isShowing());
            ready();
            idle(30 * 60000L);
            assertEquals(1, expiry.closes);
            home();

            create();
            links = ACTIVE;
            TestLease background = driver.started();
            ready();
            scene.pause().stop();
            assertEquals(1, background.closes);
            scene.restart().start().resume().visible();
            home();

            create();
            links = ACTIVE;
            TestLease revoked = driver.started();
            ready();
            permissions.denyPermissions(NEARBY);
            idle(2500);
            assertEquals(1, revoked.closes);
            home();
        }
    }
}
