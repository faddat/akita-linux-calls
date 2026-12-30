// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.View;
import android.view.WindowManager;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;

/** One explicit launch from the offline setup screen. Nothing resumes automatically. */
public final class ScanActivity extends Activity implements ScanCamera.Listener {
    private static final int DENIED = RESULT_FIRST_USER;
    private static final int EXPIRED = RESULT_FIRST_USER + 1;
    private static final int UNAVAILABLE = RESULT_FIRST_USER + 2;
    private final Handler timer = new Handler(Looper.getMainLooper());
    private final Runnable lost = this::unavailable;
    private ScanGate gate;
    private ScanCamera camera;
    private ImageView preview;
    private TextView status;
    private Bitmap bitmap;
    private int display;
    private boolean resumed, returned;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE
                | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(false);
        if (state != null || !getPackageName().equals(getCallingPackage())) {
            exit(RESULT_CANCELED, null);
            return;
        }
        String mode = getIntent().getStringExtra("mode");
        if (!"LAN".equals(mode) && !"RELAY".equals(mode) && !"PEER".equals(mode)) {
            exit(RESULT_CANCELED, null);
            return;
        }
        gate = new ScanGate(Model.Profile.valueOf(mode), SystemClock.elapsedRealtime());
        ViewKit ui = new ViewKit(this);
        LinearLayout row = ui.add(ui.page, ui.row(), 0);
        ui.add(row, ui.label("Scan " + gate.mode.label + " invite", 20, ViewKit.WHITE, true),
                0, WRAP_CONTENT, 1, 0, 0);
        ui.add(row, ui.button("Cancel", false, v -> exit(RESULT_CANCELED, null)),
                WRAP_CONTENT, WRAP_CONTENT, 0, 0, 8);
        status = ui.add(ui.page, ui.label("Waiting for camera…", 15, ViewKit.JADE, true), 12);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        preview = ui.add(ui.page, new ImageView(this), MATCH_PARENT, 0, 1, 14, 0);
        preview.setBackgroundColor(ViewKit.DARK);
        preview.setScaleType(ImageView.ScaleType.FIT_CENTER);
        preview.setSaveEnabled(false);
        preview.setContentDescription("Live rear camera preview");
        preview.addOnAttachStateChangeListener(new View.OnAttachStateChangeListener() {
            @Override public void onViewAttachedToWindow(View v) {}
            @Override public void onViewDetachedFromWindow(View v) { exit(RESULT_CANCELED, null); }
        });
        ui.note(ui.page, "Live preview only. No photos are saved. Scanning does not connect.", 12);
        timer.postDelayed(() -> exit(EXPIRED, null), ScanGate.TIMEOUT);
    }

    private boolean permitted() {
        return checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED;
    }

    @Override protected void onResume() {
        super.onResume();
        resumed = true;
        if (returned) return;
        if (!getPackageManager().hasSystemFeature(PackageManager.FEATURE_CAMERA)) {
            unavailable();
            return;
        }
        int request = gate.begin(permitted());
        if (request != 0) {
            try {
                requestPermissions(new String[]{Manifest.permission.CAMERA}, request);
            } catch (RuntimeException denied) {
                exit(DENIED, null);
            }
        } else openIfReady();
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (returned || gate == null) return;
        boolean allowed = permissions.length == 1 && results.length == 1
                && Manifest.permission.CAMERA.equals(permissions[0])
                && results[0] == PackageManager.PERMISSION_GRANTED && permitted();
        if (!gate.permission(request, allowed, SystemClock.elapsedRealtime())) return;
        if (gate.done()) exit(allowed ? EXPIRED : DENIED, null);
        else openIfReady();
    }

    @SuppressWarnings("deprecation")
    private int degrees() {
        return getWindowManager().getDefaultDisplay().getRotation() * 90;
    }

    private void openIfReady() {
        if (returned || !resumed || gate.asking() || gate.live()) return;
        if (!permitted()) { exit(DENIED, null); return; }
        if (!gate.start(SystemClock.elapsedRealtime())) { exit(EXPIRED, null); return; }
        display = degrees();
        camera = new ScanCamera(gate.mode, this);
        timer.postDelayed(lost, 10000);
        camera.open(getApplicationContext(), display);
    }

    @Override public void frame(ScanFrame value, String candidate) {
        if (returned || !gate.live()) return;
        if (!resumed || !preview.isAttachedToWindow() || display != degrees() || !permitted()) {
            exit(RESULT_CANCELED, null);
            return;
        }
        long now = SystemClock.elapsedRealtime();
        if (gate.expired(now)) { exit(EXPIRED, null); return; }
        timer.removeCallbacks(lost);
        timer.postDelayed(lost, 6000);
        if (bitmap == null || bitmap.getWidth() != value.width || bitmap.getHeight() != value.height) {
            bitmap = Bitmap.createBitmap(value.width, value.height, Bitmap.Config.ARGB_8888);
            preview.setImageBitmap(bitmap);
            status.setText("Hold one complete " + gate.mode.label + " invite in view.");
        }
        bitmap.setPixels(value.pixels, 0, value.width, 0, 0, value.width, value.height);
        preview.invalidate();
        String approved = gate.offer(candidate, now);
        if (approved != null) exit(RESULT_OK, approved);
    }

    @Override public void unavailable() { exit(UNAVAILABLE, null); }

    private void release() {
        timer.removeCallbacksAndMessages(null);
        if (gate != null) gate.close();
        if (camera != null) camera.close();
        camera = null;
        if (preview != null) preview.setImageDrawable(null);
        bitmap = null;
    }

    private void exit(int code, String invite) {
        if (returned) return;
        returned = true;
        release();
        if (code == RESULT_OK) setResult(code, new Intent().putExtra("invite", invite));
        else setResult(code);
        finish();
    }

    @Override public void onConfigurationChanged(Configuration config) {
        super.onConfigurationChanged(config);
        exit(RESULT_CANCELED, null);
    }

    @Override protected void onPause() {
        resumed = false;
        // A system permission dialog can pause this activity before it reports a decision.
        if (gate != null && !gate.asking()) exit(RESULT_CANCELED, null);
        super.onPause();
    }

    @Override protected void onStop() {
        exit(RESULT_CANCELED, null);
        super.onStop();
    }

    @Override protected void onDestroy() {
        returned = true;
        release();
        super.onDestroy();
    }
}
