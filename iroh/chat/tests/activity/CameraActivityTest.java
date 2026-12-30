// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import static org.junit.Assert.*;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.view.WindowManager;
import android.widget.RadioButton;

import org.robolectric.Robolectric;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.shadow.api.Shadow;
import org.robolectric.shadows.ShadowActivity;
import org.robolectric.shadows.ShadowApplication;
import org.robolectric.shadows.ShadowPackageManager;

import java.io.InputStream;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.Base64;

/** No active camera, permission grant or user data. Exercise the caller and a denied scanner. */
@SuppressWarnings("deprecation")
public final class CameraActivityTest extends LocalActivityTest {
    private ShadowActivity.IntentForResult openScan(ActivityController<MainActivity> scene)
            throws Exception {
        return openScan(scene, "LAN");
    }

    private ShadowActivity.IntentForResult openScan(ActivityController<MainActivity> scene, String mode)
            throws Exception {
        tap("Scan QR");
        ShadowActivity window = Shadow.extract(app);
        var request = window.getNextStartedActivityForResult();
        assertNotNull(request);
        assertEquals(ScanActivity.class.getName(), request.intent.getComponent().getClassName());
        assertEquals(app.getPackageName(), request.intent.getComponent().getPackageName());
        assertEquals(mode, request.intent.getStringExtra("mode"));
        assertNull(request.intent.getData());
        scene.pause().stop();
        return request;
    }

    private void peerScan(ActivityController<MainActivity> scene) throws Exception {
        String direct = "Try a direct connection";
        tap("Internet relay");
        tap(direct);
        checkInternet(true, true);
        var request = openScan(scene, "PEER");
        // Return synthetic decoded data without opening a camera or starting a session.
        byte[] url = "https://sample.relay.n0.iroh.link./".getBytes(StandardCharsets.US_ASCII);
        byte[] payload = new byte[48 + url.length];
        Arrays.fill(payload, (byte) 12);
        System.arraycopy(url, 0, payload, 48, url.length);
        String code = "mmp1." + Base64.getUrlEncoder().withoutPadding().encodeToString(payload);
        Intent data = new Intent().putExtra("invite", code);
        scene.restart().start();
        app.onActivityResult(request.requestCode, Activity.RESULT_OK, data);
        scene.resume().visible();
        assertFalse(data.hasExtra("invite"));
        assertNotNull(find("Remove invite"));
        checkInternet(false, false);
        tap(direct);
        assertNotNull(find("Remove invite"));
        checkInternet(true, true);
        tap(direct);
        assertNull(find("Remove invite"));
        checkInternet(false, true);
        assertNull(find("Copy invite"));
        tap("Local network");
        tickUntil("local mode after scan", () -> find(LOOP) != null);
        assertTrue(((RadioButton) find(LOOP)).isChecked());
    }

    private void result(ActivityController<MainActivity> scene, int request, int status, Intent data)
            throws Exception {
        scene.restart().start();
        app.onActivityResult(request, status, data);
        scene.resume().visible();
        tickUntil("scan return", () -> find(LOOP) != null && find("Start sharing") != null);
        assertTrue(((RadioButton) find(LOOP)).isChecked());
        assertTrue(find("Start sharing").isEnabled());
        assertNull(find("Copy invite"));
    }

    private int denied(Intent intent, boolean cancel) {
        try (var activity = Robolectric.buildActivity(ScanActivity.class, intent)) {
            ScanActivity scanner = activity.get();
            ShadowActivity shadow = Shadow.extract(scanner);
            shadow.setCallingPackage(app.getPackageName());
            activity.setup();
            assertTrue((scanner.getWindow().getAttributes().flags
                    & WindowManager.LayoutParams.FLAG_SECURE) != 0);
            var prompt = shadow.getLastRequestedPermission();
            assertNotNull(prompt);
            assertArrayEquals(new String[]{Manifest.permission.CAMERA}, prompt.requestedPermissions);
            if (cancel) {
                assertTrue(match(scanner.getWindow().getDecorView(), "Cancel").performClick());
            }
            // A late reply must not change a user's cancellation.
            scanner.onRequestPermissionsResult(prompt.requestCode, prompt.requestedPermissions,
                    new int[]{PackageManager.PERMISSION_DENIED});
            assertTrue(scanner.isFinishing());
            assertNull(shadow.getResultIntent());
            int status = shadow.getResultCode();
            assertEquals(cancel ? Activity.RESULT_CANCELED : Activity.RESULT_FIRST_USER, status);
            return status;
        }
    }

    @Override
    void picker(ActivityController<MainActivity> scene) throws Exception {
        super.picker(scene);
        ShadowPackageManager devices = Shadow.extract(app.getPackageManager());
        devices.setSystemFeature(PackageManager.FEATURE_CAMERA, true);
        ShadowApplication application = Shadow.extract(app.getApplication());
        application.denyPermissions(Manifest.permission.CAMERA);
        assertNull(((ShadowActivity) Shadow.extract(app)).getLastRequestedPermission());
        for (boolean cancel : new boolean[]{true, false}) {
            var request = openScan(scene);
            result(scene, request.requestCode, denied(request.intent, cancel), null);
            assertNotNull(find("Scan QR"));
            assertNotNull(find("Import QR image"));
            assertNull(find("Remove invite"));
            if (!cancel) {
                assertNotNull(find("Camera permission denied. You can still import a QR image."));
            }
            System.out.println(cancel ? "cancel" : "denied");
        }
        peerScan(scene);
    }

    @Override
    String importMacCode(ActivityController<MainActivity> scene, InputStream from, Path base)
            throws Exception {
        Code code = readCode(from);
        var request = openScan(scene);
        // Exercise the production frame reader, detector, stability gate and result handler.
        // The camera hardware and permission acceptance are deliberately outside this test.
        Bitmap bitmap = BitmapFactory.decodeByteArray(code.png(), 0, code.png().length);
        assertNotNull(bitmap);
        int n = bitmap.getWidth(), stride = n + 23;
        assertTrue(n == bitmap.getHeight() && n >= 240 && n <= 900);
        ByteBuffer plane = ByteBuffer.allocate(stride * n);
        for (int y = 0; y < n; y++) {
            for (int x = 0; x < n; x++) {
                plane.put(y * stride + x, (byte) bitmap.getPixel(n - 1 - y, x));
            }
        }
        bitmap.recycle();
        ScanGate gate = new ScanGate(Model.Profile.LAN, 0);
        assertEquals(0, gate.begin(true));
        assertTrue(gate.start(0));
        String invite = null;
        for (int i = 1; i <= 2; i++) {
            var frame = ScanFrame.read(plane, n, n, stride, 1, 0, 0, n, n, 90);
            String decoded = QrCodec.decode(frame.pixels, n, n, Model.Profile.LAN);
            assertNotNull(decoded);
            invite = gate.offer(decoded, i * 250L);
            if (i == 1) assertNull(invite);
        }
        assertNotNull(invite);
        assertTrue(gate.done());
        Intent data = new Intent().putExtra("invite", invite);
        result(scene, request.requestCode, Activity.RESULT_OK, data);
        assertFalse(data.hasExtra("invite"));
        assertNotNull(find("Remove invite"));
        assertNull(find("Scan QR"));
        System.out.println("scan");
        return code.peer();
    }
}
