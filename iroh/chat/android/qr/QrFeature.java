// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ContentResolver;
import android.content.Intent;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.net.Uri;
import android.os.CancellationSignal;
import android.os.Handler;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;

import java.io.IOException;
import java.io.InputStream;
import java.util.concurrent.SynchronousQueue;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;

/** Image selection and optional live scans are only offered while sharing is off. */
final class QrFeature {
    static final boolean ENABLED = true;
    private static final String RETRY = "Choose a clear local JPEG or PNG with one invite for this mode.";
    private static final ThreadPoolExecutor WORKER = new ThreadPoolExecutor(
            0, 1, 20, TimeUnit.SECONDS, new SynchronousQueue<>());
    private final Handler main = new Handler(Looper.getMainLooper());
    private final QrGate gate = new QrGate();
    private String hint = "";
    private Runnable redraw;
    private CancellationSignal cancel;
    private int scanRequest;

    boolean waiting() { return gate.waiting(); }
    boolean busy() { return gate.busy(); }
    Model.Profile profile() { return gate.profile(); }

    void reset() {
        gate.clear();
        scanRequest = 0;
        hint = "";
        redraw = null;
        main.removeCallbacksAndMessages(null);
        if (cancel != null) cancel.cancel();
        cancel = null;
    }

    private void abort(String message) {
        Runnable update = redraw;
        reset();
        hint = message;
        if (update != null) update.run();
    }

    private void expire(int request, int delay) {
        main.postDelayed(() -> {
            if (gate.matches(request)) abort("Image selection expired. Please try again.");
        }, delay);
    }

    void setup(Activity activity, ViewKit ui, LinearLayout page, Model.Profile mode, Runnable draw) {
        if (busy()) {
            ui.note(page, scanRequest != 0 ? "Scanning invite…"
                    : waiting() ? "Waiting for the picker…" : "Reading QR image…", 14);
            ui.add(page, ui.button("Cancel import", false, v -> abort("")), 10);
        } else if (gate.loaded()) {
            ui.note(page, mode == gate.profile()
                    ? "Invite ready. Start sharing, then check the invite and tap Connect."
                    : "Peer invite ready. Select “Try a direct connection” again to use it, or remove the invite.", 14);
            ui.add(page, ui.button("Remove invite", false, v -> { reset(); draw.run(); }), 10);
        } else {
            if (ScanOption.ENABLED) {
                ui.add(page, ui.button("Scan QR", false, v -> scan(activity, mode, draw)), 12);
                ui.note(page, "Use the rear camera for one invite. No photo is saved.", 8);
            }
            ui.add(page, ui.button("Import QR image", false, v -> choose(activity, mode, draw)), 12);
            ui.note(page, hint.isEmpty() ? "Optional · choose a private photo before sharing." : hint, 8);
        }
    }

    @SuppressWarnings("deprecation")
    private void scan(Activity activity, Model.Profile mode, Runnable draw) {
        if (!ScanOption.ENABLED) return;
        int request = gate.launch(mode, SystemClock.elapsedRealtime());
        if (request == 0) return;
        scanRequest = request;
        redraw = draw;
        Intent intent = new Intent().setClassName(activity, "org.manjaro.mobile.chat.ScanActivity")
                .putExtra("mode", mode.name());
        expire(request, 120000);
        try {
            activity.startActivityForResult(intent, request);
            draw.run();
        } catch (RuntimeException unavailable) {
            abort("Camera unavailable. Import an image instead.");
        }
    }

    @SuppressWarnings("deprecation")
    private void choose(Activity activity, Model.Profile mode, Runnable draw) {
        int request = gate.launch(mode, SystemClock.elapsedRealtime());
        if (request == 0) return;
        redraw = draw;
        Intent pick = new Intent(Intent.ACTION_OPEN_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType("image/*")
                .putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"image/jpeg", "image/png"})
                .putExtra(Intent.EXTRA_LOCAL_ONLY, true)
                .putExtra(Intent.EXTRA_ALLOW_MULTIPLE, false);
        expire(request, 120000);
        try {
            activity.startActivityForResult(pick, request);
            draw.run();
        } catch (RuntimeException unavailable) {
            abort("The system image picker is unavailable.");
        }
    }

    static Uri single(Intent data) {
        if (data == null) return null;
        Uri uri = data.getData();
        if (uri == null || !ContentResolver.SCHEME_CONTENT.equals(uri.getScheme())
                || uri.getAuthority() == null || uri.getAuthority().isEmpty()) return null;
        ClipData items = data.getClipData();
        if (items != null && (items.getItemCount() != 1 || !uri.equals(items.getItemAt(0).getUri())))
            return null;
        return uri;
    }

    void result(Activity activity, int request, int status, Intent data, Model.Profile mode, Runnable draw) {
        if (!gate.matches(request) || !waiting()) return;
        if (ScanOption.ENABLED && scanRequest == request) {
            if (status == Activity.RESULT_CANCELED) { abort(""); return; }
            if (status != Activity.RESULT_OK) {
                if (status == Activity.RESULT_FIRST_USER)
                    abort("Camera permission denied. You can still import a QR image.");
                else if (status == Activity.RESULT_FIRST_USER + 1)
                    abort("Scan timed out. Hold one " + mode.label + " code in view and try again.");
                else abort("Camera unavailable. Import an image instead.");
                return;
            }
            try {
                if (data == null || data.getData() != null || data.getClipData() != null
                        || !gate.read(request, mode, SystemClock.elapsedRealtime())
                        || !gate.finish(request, mode, SystemClock.elapsedRealtime(),
                                data.getStringExtra("invite"))) {
                    abort(RETRY);
                    return;
                }
                data.removeExtra("invite");
                main.removeCallbacksAndMessages(null);
                scanRequest = 0;
                redraw = null;
                hint = "";
                draw.run();
            } catch (RuntimeException invalid) {
                abort(RETRY);
            }
            return;
        }
        if (status != Activity.RESULT_OK) { abort(""); return; }
        if (!gate.read(request, mode, SystemClock.elapsedRealtime())) { abort(RETRY); return; }
        try {
            Uri image = single(data);
            if (image == null) { abort(RETRY); return; }
            ContentResolver resolver = activity.getApplicationContext().getContentResolver();
            CancellationSignal signal = new CancellationSignal();
            cancel = signal;
            main.removeCallbacksAndMessages(null);
            expire(request, 15000);
            WORKER.execute(() -> {
                String value = load(resolver, image, signal, mode);
                main.post(() -> {
                    if (!gate.matches(request)) return;
                    boolean ok = gate.finish(request, mode, SystemClock.elapsedRealtime(), value);
                    main.removeCallbacksAndMessages(null);
                    hint = ok ? "" : RETRY;
                    cancel = null;
                    Runnable update = redraw;
                    redraw = null;
                    if (update != null) update.run();
                });
            });
            draw.run();
        } catch (RuntimeException invalid) {
            abort(RETRY);
        }
    }

    private static String load(ContentResolver resolver, Uri uri, CancellationSignal signal,
                               Model.Profile mode) {
        try (ParcelFileDescriptor file = resolver.openFileDescriptor(uri, "r", signal)) {
            if (file == null) return null;
            byte[] data;
            try (InputStream input = new ParcelFileDescriptor.AutoCloseInputStream(file)) {
                data = QrCodec.readImage(input, file.getStatSize());
            }
            if (data == null || signal.isCanceled()) return null;
            BitmapFactory.Options bounds = new BitmapFactory.Options();
            bounds.inJustDecodeBounds = true;
            BitmapFactory.decodeByteArray(data, 0, data.length, bounds);
            int sample = QrCodec.sample(bounds.outWidth, bounds.outHeight);
            if (sample == 0 || !("image/jpeg".equals(bounds.outMimeType)
                    || "image/png".equals(bounds.outMimeType))) return null;
            BitmapFactory.Options opts = new BitmapFactory.Options();
            opts.inSampleSize = sample;
            opts.inScaled = false;
            opts.inPreferredConfig = Bitmap.Config.ARGB_8888;
            Bitmap image = BitmapFactory.decodeByteArray(data, 0, data.length, opts);
            if (image == null) return null;
            int w = image.getWidth(), h = image.getHeight();
            int[] pixels;
            try {
                if (signal.isCanceled() || QrCodec.sample(w, h) != 1) return null;
                pixels = new int[w * h];
                image.getPixels(pixels, 0, w, 0, 0, w, h);
            } finally {
                image.recycle();
            }
            return signal.isCanceled() ? null : QrCodec.decode(pixels, w, h, mode);
        } catch (IOException | RuntimeException invalid) {
            return null;
        }
    }

    String fill(Model model, EditText field) {
        if (!gate.loaded()) return "";
        String value = gate.consume(model, field.length() == 0);
        if (value == null) return "Invite left unchanged.";
        field.setText(value);
        return "QR invite filled in. Check it, then tap Connect.";
    }

    static AlertDialog display(Activity activity, ViewKit ui, Model model) {
        if (model.phase != Model.Phase.READY) return null;
        int[] pixels = QrCodec.render(model.invite, model.profile);
        if (pixels == null) return null;
        ImageView image = new ImageView(activity);
        image.setAdjustViewBounds(true);
        image.setMaxHeight(ui.dp(390));
        image.setScaleType(ImageView.ScaleType.FIT_CENTER);
        image.setSaveEnabled(false);
        image.setContentDescription("Private invite QR code");
        image.setImageBitmap(Bitmap.createBitmap(pixels, QrCodec.SIZE, QrCodec.SIZE, Bitmap.Config.ARGB_8888));
        AlertDialog dialog = new AlertDialog.Builder(activity)
                .setTitle("Your " + model.profile.label + " invite")
                .setMessage("Show only to your friend. Keep sharing until they connect.")
                .setView(image).setPositiveButton("Done", null).create();
        dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        dialog.setOnDismissListener(d -> image.setImageDrawable(null));
        dialog.show();
        return dialog;
    }
}
