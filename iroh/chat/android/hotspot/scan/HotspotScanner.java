// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.Manifest;
import android.app.AlertDialog;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.view.View;
import android.view.WindowManager;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.util.function.Consumer;

/** One explicit LAN scan in the sharing lobby. All callbacks run on the main thread. */
final class HotspotScanner {
    static final boolean ENABLED = true;
    private static final String CAMERA = Manifest.permission.CAMERA;
    private static final String DENIED = "Camera permission denied. You can paste an invite instead.";
    private static final String UNAVAILABLE = "Camera unavailable. You can paste an invite instead.";
    private static final String EXPIRED = "Scan timed out. Try again with one LAN invite in view.";
    private final Handler timer = new Handler(Looper.getMainLooper());
    private final Runnable lost = () -> fail(UNAVAILABLE);
    private MainActivity owner;
    private Consumer<String> result, notice;
    private AlertDialog dialog;
    private ScanGate gate;
    private ScanCamera camera;
    private ImageView preview;
    private TextView status;
    private Bitmap bitmap;
    private int display;
    private boolean resumed;

    // Only the resumed host's explicit Scan button can create a gate.
    void show(MainActivity owner, ViewKit ui, Consumer<String> result, Consumer<String> notice) {
        if (gate != null || owner.isFinishing() || owner.isDestroyed() || !ui.page.isAttachedToWindow()) return;
        if (!owner.getPackageManager().hasSystemFeature(PackageManager.FEATURE_CAMERA)) {
            notice.accept(UNAVAILABLE);
            return;
        }
        this.owner = owner;
        this.result = result;
        this.notice = notice;
        resumed = true;
        display = degrees();
        ScanGate scan = gate = new ScanGate(Model.Profile.LAN, SystemClock.elapsedRealtime());
        int request = scan.begin(permitted());
        // Nearby devices uses lower IDs. Voice starts at 0x4000.
        if (scan.done() || request >= 0x4000) { fail(UNAVAILABLE); return; }
        timer.postDelayed(() -> fail(EXPIRED), ScanGate.TIMEOUT);
        try {
            showDialog(ui);
            if (gate != scan) return;
            if (request == 0) openIfReady();
            else owner.requestPermissions(new String[]{CAMERA}, request);
        } catch (RuntimeException unavailable) {
            fail(UNAVAILABLE);
        }
    }

    private void showDialog(ViewKit ui) {
        ScrollView scroll = new ScrollView(owner);
        scroll.setSaveEnabled(false);
        scroll.setSaveFromParentEnabled(false);
        scroll.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        scroll.setImportantForContentCapture(View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS);
        LinearLayout body = ui.column();
        scroll.addView(body);
        body.setBackgroundColor(ViewKit.DARK);
        body.setPadding(ui.dp(16), ui.dp(14), ui.dp(16), ui.dp(16));
        status = ui.add(body, ui.label("Waiting for camera…", 15, ViewKit.JADE, true), 0);
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        int height = Math.min(ui.dp(360), owner.getResources().getDisplayMetrics().heightPixels / 2);
        preview = ui.add(body, new ImageView(owner), LinearLayout.LayoutParams.MATCH_PARENT, height, 0, 12, 0);
        preview.setSaveEnabled(false);
        preview.setScaleType(ImageView.ScaleType.FIT_CENTER);
        preview.setBackgroundColor(ViewKit.INK);
        preview.setContentDescription("Live rear camera preview");
        ui.note(body, "Scanning fills the invite field. No photo is saved. Tap Connect when ready.", 12);
        AlertDialog current = dialog = new AlertDialog.Builder(owner).setTitle("Scan LAN invite")
                .setView(scroll).setNegativeButton("Cancel", null).create();
        current.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE
                | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        current.setOnDismissListener(d -> { if (dialog == current) close(); });
        preview.addOnAttachStateChangeListener(new View.OnAttachStateChangeListener() {
            @Override public void onViewAttachedToWindow(View v) {
                // Let attachment finish before a synchronous camera failure can dismiss the window.
                timer.post(() -> { if (dialog == current) openIfReady(); });
            }

            @Override public void onViewDetachedFromWindow(View v) {
                if (dialog != current) return;
                // Detachment can itself be part of dismissal. Avoid recursive window removal.
                dialog = null;
                close();
                if (current.isShowing()) timer.post(current::dismiss);
            }
        });
        current.show();
        // Invalidate the gate on the tap itself, before any queued frame can match.
        current.getButton(AlertDialog.BUTTON_NEGATIVE).setOnClickListener(v -> {
            if (dialog == current) close();
        });
    }

    private boolean permitted() {
        return owner.checkSelfPermission(CAMERA) == PackageManager.PERMISSION_GRANTED;
    }

    @SuppressWarnings("deprecation")
    private int degrees() {
        return owner.getWindowManager().getDefaultDisplay().getRotation() * 90;
    }

    void permission(int request, String[] names, int[] results) {
        if (gate == null || !gate.asking()) return;
        boolean granted = names != null && names.length == 1 && CAMERA.equals(names[0])
                && results != null && results.length == 1 && results[0] == PackageManager.PERMISSION_GRANTED
                && permitted();
        if (!gate.permission(request, granted, SystemClock.elapsedRealtime())) return;
        if (gate.done()) fail(granted ? EXPIRED : DENIED);
        else openIfReady();
    }

    void resume() {
        resumed = true;
        openIfReady();
    }

    void pause() {
        resumed = false;
        // Android can pause the activity during a permission request. No camera is open then.
        if (gate != null && !gate.asking()) close();
    }

    private void openIfReady() {
        ScanGate scan = gate;
        if (scan == null || !resumed || scan.asking() || scan.live()
                || !dialog.isShowing() || !preview.isAttachedToWindow()) return;
        if (owner.isFinishing() || owner.isDestroyed() || degrees() != display) { close(); return; }
        if (!permitted()) { fail(DENIED); return; }
        if (!scan.start(SystemClock.elapsedRealtime())) { fail(EXPIRED); return; }
        camera = new ScanCamera(scan.mode, new ScanCamera.Listener() {
            @Override public void frame(ScanFrame value, String candidate) {
                if (gate == scan) HotspotScanner.this.frame(value, candidate);
            }
            @Override public void unavailable() {
                if (gate == scan) fail(UNAVAILABLE);
            }
        });
        timer.postDelayed(lost, 10000);
        camera.open(owner.getApplicationContext(), display);
    }

    void frame(ScanFrame value, String candidate) {
        if (gate == null || !gate.live()) return;
        if (!resumed || owner.isFinishing() || owner.isDestroyed() || !dialog.isShowing()
                || !preview.isAttachedToWindow() || degrees() != display) { close(); return; }
        if (!permitted()) { fail(DENIED); return; }
        long now = SystemClock.elapsedRealtime();
        if (gate.expired(now)) { fail(EXPIRED); return; }
        timer.removeCallbacks(lost);
        timer.postDelayed(lost, 6000);
        if (bitmap == null || bitmap.getWidth() != value.width || bitmap.getHeight() != value.height) {
            bitmap = Bitmap.createBitmap(value.width, value.height, Bitmap.Config.ARGB_8888);
            preview.setImageBitmap(bitmap);
            status.setText("Hold one complete LAN invite in view.");
        }
        bitmap.setPixels(value.pixels, 0, value.width, 0, 0, value.width, value.height);
        preview.invalidate();
        String approved = gate.offer(candidate, now);
        if (approved != null) {
            Consumer<String> accepted = result;
            close();
            accepted.accept(approved);
        }
    }

    private void fail(String message) {
        Consumer<String> report = notice;
        close();
        if (report != null) report.accept(message);
    }

    void close() {
        timer.removeCallbacksAndMessages(null);
        AlertDialog current = dialog;
        dialog = null;
        if (gate != null) gate.close();
        gate = null;
        if (camera != null) camera.close();
        camera = null;
        if (preview != null) preview.setImageDrawable(null);
        preview = null;
        bitmap = null;
        status = null;
        result = notice = null;
        owner = null;
        resumed = false;
        if (current != null && current.isShowing()) current.dismiss();
    }
}
