// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import static org.junit.Assert.*;

import android.Manifest;
import android.app.Dialog;
import android.content.Context;
import android.content.pm.PackageManager;
import android.view.WindowManager;
import android.widget.EditText;

import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.Implementation;
import org.robolectric.annotation.Implements;
import org.robolectric.shadow.api.Shadow;
import org.robolectric.shadows.ShadowApplication;
import org.robolectric.shadows.ShadowDialog;
import org.robolectric.shadows.ShadowPackageManager;
import org.robolectric.util.ReflectionHelpers;

import java.nio.ByteBuffer;
import java.util.Arrays;
import java.util.Base64;

/** Extend the local-only network test with a simulated in-place camera. */
@Config(sdk = 35, instrumentedPackages = "org.manjaro.mobile.chat",
        shadows = {HotspotActivityTest.TestNetworks.class, HotspotActivityTest.Start.class,
                HotspotScanTest.TestCamera.class})
@SuppressWarnings("deprecation")
public final class HotspotScanTest extends HotspotActivityTest {
    @Implements(value = ScanCamera.class, isInAndroidSdk = false)
    public static final class TestCamera {
        private static int opens;
        @Implementation protected void open(Context context, int rotation) { opens++; }
    }

    private static final String BUTTON = "Scan friend’s QR";
    private Dialog last;
    private HotspotScanner scanner;

    private void launch(int number) {
        tap(BUTTON);
        assertEquals(number, TestCamera.opens);
        last = ShadowDialog.getLatestDialog();
        assertTrue(last.isShowing());
        assertTrue((last.getWindow().getAttributes().flags & WindowManager.LayoutParams.FLAG_SECURE) != 0);
    }

    private String scan(int identity, EditText editor) {
        byte[] bytes = new byte[54];
        Arrays.fill(bytes, (byte) identity);
        bytes[32] = (byte) 192;
        bytes[33] = (byte) 168;
        bytes[34] = 43;
        bytes[35] = 51;
        String ticket = "mm1." + Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        int[] pixels = QrCodec.render(ticket, Model.Profile.LAN);
        int n = QrCodec.SIZE, stride = n + 12;
        ByteBuffer plane = ByteBuffer.allocate(stride * n);
        for (int y = 0; y < n; y++)
            for (int x = 0; x < n; x++)
                plane.put(y * stride + x, (byte) pixels[y * n + x]);
        for (int i = 0; i < 2; ++i) {
            var frame = ScanFrame.read(plane, n, n, stride, 1, 0, 0, n, n, 0);
            String decoded = QrCodec.decode(frame.pixels, n, n, Model.Profile.LAN);
            assertTrue(ticket.equals(decoded));
            scanner.frame(frame, decoded);
            idle(220);
            if (i == 0) {
                assertTrue(last.isShowing());
                assertEquals(0, editor.length());
            }
        }
        assertFalse(last.isShowing());
        return ticket;
    }

    @Override void scanner(ActivityController<MainActivity> scene) {
        MainActivity app = scene.get();
        HotspotFeature hotspot = ReflectionHelpers.getField(app, "hotspot");
        scanner = ReflectionHelpers.getField(hotspot, "scanner");
        EditText editor = ReflectionHelpers.getField(app, "editor");
        ShadowApplication permissions = Shadow.extract(app.getApplication());
        ShadowPackageManager devices = Shadow.extract(app.getPackageManager());
        devices.setSystemFeature(PackageManager.FEATURE_CAMERA, true);
        permissions.grantPermissions(Manifest.permission.CAMERA);
        assertNull(ReflectionHelpers.getField(scanner, "camera"));
        launch(1);
        assertTrue(((android.app.AlertDialog) last)
                .getButton(android.app.AlertDialog.BUTTON_NEGATIVE).performClick());
        // Do not wait for the dialog's asynchronous dismissal first.
        assertNull(ReflectionHelpers.getField(scanner, "gate"));
        idle(0);
        assertNull(ReflectionHelpers.getField(scanner, "camera"));
        launch(2);
        scene.pause();
        idle(0);
        assertFalse(last.isShowing());
        scene.resume().visible();
        assertEquals(2, TestCamera.opens);
        launch(3);
        scan(0xab, editor); // Same identity as the local ready event.
        assertEquals(0, editor.length());
        launch(4);
        String decoded = scan(0x47, editor);
        assertTrue(decoded.equals(editor.getText().toString()));
        tap(BUTTON);
        assertTrue(decoded.equals(editor.getText().toString()));
        assertEquals(4, TestCamera.opens);
        Model state = ReflectionHelpers.getField(app, "model");
        assertEquals(Model.Phase.READY, state.phase);
        editor.setText("");
        launch(5);
        idle(10500);
        assertFalse(last.isShowing());
        assertNull(ReflectionHelpers.getField(scanner, "camera"));
        assertEquals(0, editor.length());
        launch(6);
        // The parent test drops the address while the dialog is open.
    }

    @Override void stopped() {
        assertFalse(last.isShowing());
        assertNull(ReflectionHelpers.getField(scanner, "camera"));
        assertEquals(6, TestCamera.opens);
    }
}
