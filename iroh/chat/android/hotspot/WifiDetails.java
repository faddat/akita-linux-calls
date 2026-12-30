// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.app.AlertDialog;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.WindowManager;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.util.Arrays;

/** One short-lived reveal. Credentials stay out of chat, clipboards and saved view state. */
final class WifiDetails {
    private final Handler timer = new Handler(Looper.getMainLooper());
    private AlertDialog active;

    void hide() {
        timer.removeCallbacksAndMessages(null);
        if (active != null) active.dismiss();
        active = null;
    }

    private static TextView value(ViewKit ui, LinearLayout body, String caption, String text) {
        ui.add(body, ui.label(caption, 14, ViewKit.MUTED, true), 12);
        TextView field = ui.add(body, ui.label(text, 19, ViewKit.WHITE, false), 4);
        field.setTypeface(Typeface.MONOSPACE);
        field.setTextDirection(View.TEXT_DIRECTION_LTR);
        field.setTextIsSelectable(false);
        return field;
    }

    void show(MainActivity owner, ViewKit ui, HotspotDriver.Lease lease) {
        if (active != null || owner.isFinishing() || owner.isDestroyed()) return;
        String name = lease.name(), password = lease.password(), mode = lease.security();
        if (!HotspotDriver.valid(name, password, mode)) return;
        ScrollView scroll = new ScrollView(owner);
        scroll.setSaveEnabled(false);
        scroll.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS);
        scroll.setImportantForContentCapture(View.IMPORTANT_FOR_CONTENT_CAPTURE_NO_EXCLUDE_DESCENDANTS);
        LinearLayout body = ui.column();
        scroll.addView(body, new ScrollView.LayoutParams(
                ScrollView.LayoutParams.MATCH_PARENT, ScrollView.LayoutParams.WRAP_CONTENT));
        body.setBackgroundColor(ViewKit.DARK);
        body.setPadding(ui.dp(18), ui.dp(10), ui.dp(18), ui.dp(18));
        ui.note(body, "Use the other device’s Wi-Fi settings. Keep these details private. "
                + "They hide after 45 seconds.", 4);
        TextView ssid = value(ui, body, "Network · " + mode, name);
        TextView key = value(ui, body, "Password", password);
        ImageView code = new ImageView(owner);
        int[] pixels = WifiCode.render(name, password, mode);
        if (pixels != null) {
            try {
                code.setImageBitmap(Bitmap.createBitmap(pixels, WifiCode.SIZE, WifiCode.SIZE,
                        Bitmap.Config.ARGB_8888));
            } finally {
                Arrays.fill(pixels, 0);
            }
            code.setBackgroundColor(Color.WHITE);
            code.setAdjustViewBounds(true);
            code.setMaxHeight(ui.dp(340));
            code.setScaleType(ImageView.ScaleType.FIT_CENTER);
            code.setSaveEnabled(false);
            code.setContentDescription("Private Wi-Fi network QR code");
            ui.add(body, code, 14);
            ui.note(body, "Scan with the system camera or Wi-Fi settings to join. "
                    + "Chat has a separate invite.", 10);
        }
        AlertDialog dialog = new AlertDialog.Builder(owner).setTitle("Wi-Fi details")
                .setView(scroll).setPositiveButton("Hide", null).create();
        dialog.getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        dialog.setOnDismissListener(d -> {
            ssid.setText("");
            key.setText("");
            code.setImageDrawable(null);
            if (active == dialog) {
                timer.removeCallbacksAndMessages(null);
                active = null;
            }
        });
        active = dialog;
        dialog.show();
        timer.postDelayed(this::hide, 45000);
    }
}
