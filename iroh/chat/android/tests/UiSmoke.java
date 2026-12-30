// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.graphics.Rect;
import android.os.Build;
import android.os.Bundle;
import android.os.SystemClock;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.RadioButton;
import android.widget.TextView;

/** Opt in only on a clean, disposable AVD. All interaction ends before Start. */
public final class UiSmoke extends Instrumentation {
    private static final String TARGET = "org.manjaro.mobile.chat";
    private static final String LOCAL = "Local network", RELAY = "Internet relay";
    private static final String DIRECT = "Try a direct connection";
    private static final String DIRECT_NOTICE = "Both devices must enable this. Iroh uses a public relay "
            + "for setup and may keep using it. After the inviter accepts, each person can see the "
            + "other’s public and local IP addresses. Share only with someone you trust.";
    private static final String LOOP = "Loopback test   127.0.0.1";
    private static final String IMPORT = "Import QR image";
    private static final String DISCLOSURE = "n0’s public relay can see your IP address, relay ID, "
            + "and the timing and volume of traffic. Message content is end-to-end encrypted.";
    private static final String RELAY_START = "Start Internet relay", PEER_START = "Start Internet peer mode";
    private String optIn;
    private String phase = "guard";
    private Activity screen;
    private long deadline;

    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        optIn = args == null ? null : args.getString("fixture");
        start();
    }

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private void checkStorage(boolean after) throws Exception {
        Context context = getTargetContext();
        check(UiGuard.clean(context.getDataDir().toPath(), false, after));
        check(UiGuard.clean(context.createDeviceProtectedStorageContext().getDataDir().toPath(),
                true, after));
    }

    private void preflight() throws Exception {
        Context context = getTargetContext();
        String id = context.getPackageName();
        check(TARGET.equals(id) || (TARGET + ".voice").equals(id));
        boolean debug = (context.getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0;
        check(Build.SUPPORTED_ABIS.length != 0 && UiGuard.allowed(optIn, debug, Build.VERSION.SDK_INT,
                Build.HARDWARE, Build.PRODUCT, Build.DEVICE, Build.FINGERPRINT, Build.SUPPORTED_ABIS[0]));
        phase = "fresh_data";
        checkStorage(false);
    }

    private static TextView find(View view, String label) {
        if (view instanceof TextView && label.contentEquals(((TextView) view).getText()))
            return (TextView) view;
        TextView match = null;
        if (view instanceof ViewGroup) {
            ViewGroup group = (ViewGroup) view;
            for (int i = 0; i < group.getChildCount(); ++i) {
                TextView item = find(group.getChildAt(i), label);
                if (item != null) {
                    check(match == null);
                    match = item;
                }
            }
        }
        return match;
    }

    // A control below the fold must actually scroll into the visible foreground.
    private static boolean visible(View view) {
        if (view == null || !view.isShown() || !view.isAttachedToWindow()
                || view.getWidth() == 0 || view.getHeight() == 0) return false;
        Rect area = new Rect();
        if (view.getLocalVisibleRect(area) && area.width() >= view.getWidth() - 1
                && area.height() >= view.getHeight() - 1) return true;
        view.requestRectangleOnScreen(new Rect(0, 0, view.getWidth(), view.getHeight()), true);
        return false;
    }

    private interface Step { boolean run(View root); }

    private void await(Step step) {
        long end = Math.min(deadline, SystemClock.elapsedRealtime() + 8000);
        while (SystemClock.elapsedRealtime() < end) {
            boolean[] state = {false, false};
            runOnMainSync(() -> {
                try {
                    check(!screen.isFinishing() && !screen.isDestroyed());
                    View root = screen.findViewById(android.R.id.content);
                    if (screen.hasWindowFocus() && root != null && root.isLaidOut()
                            && !root.isLayoutRequested()) state[0] = step.run(root);
                } catch (RuntimeException | AssertionError | LinkageError failure) {
                    state[1] = true;
                }
            });
            check(!state[1]);
            if (state[0]) return;
            SystemClock.sleep(60);
        }
        throw new AssertionError();
    }

    private void click(String label) {
        // Never activate a start, copy, picker or other external action.
        check(label.equals(LOOP) || label.equals("Refresh") || label.equals(LOCAL)
                || label.equals(RELAY) || label.equals(DIRECT));
        await(root -> {
            TextView control = find(root, label);
            if (!visible(control)) return false;
            check(control instanceof Button && control.isEnabled() && control.isClickable());
            if (label.equals(LOOP)) check(control instanceof RadioButton);
            check(control.performClick());
            return true;
        });
    }

    private void checkMode(boolean relay) {
        await(root -> {
            TextView local = find(root, LOCAL), internet = find(root, RELAY);
            if (local == null || internet == null || !visible(find(root, "Offline"))) return false;
            check(local.isSelected() != relay && internet.isSelected() == relay);
            check((find(root, IMPORT) != null) == QrFeature.ENABLED);
            check(find(root, relay ? "Start sharing" : RELAY_START) == null && find(root, PEER_START) == null);
            if (relay) check(find(root, LOOP) == null);
            else check(find(root, DISCLOSURE) == null && find(root, DIRECT) == null);
            return true;
        });
        if (relay) await(root -> {
            TextView choice = find(root, DIRECT);
            if (!visible(choice)) return false;
            check(choice instanceof CheckBox && !((CheckBox) choice).isChecked()
                    && choice.isEnabled() && choice.isClickable() && !choice.isSaveEnabled());
            return true;
        });
        await(root -> {
            TextView start = find(root, relay ? RELAY_START : "Start sharing");
            return visible(start) && start instanceof Button && start.isEnabled();
        });
        if (QrFeature.ENABLED) await(root -> {
            TextView button = find(root, IMPORT);
            return visible(button) && button instanceof Button && button.isEnabled();
        });
    }

    private void checkInternet(boolean peer) {
        String start = peer ? PEER_START : RELAY_START;
        await(root -> {
            check(((CheckBox) find(root, DIRECT)).isChecked() == peer);
            check(find(root, peer ? RELAY_START : PEER_START) == null);
            check(find(root, peer ? "Allow test calls over relay" : "Allow test calls") == null);
            TextView calls = find(root, peer ? "Allow test calls" : "Allow test calls over relay");
            check(VoiceFeature.ENABLED ? calls instanceof CheckBox && !((CheckBox) calls).isChecked()
                    : calls == null);
            return visible(find(root, "This device contacts n0 only when you tap " + start + "."));
        });
        await(root -> visible(find(root, start)));
    }

    private void exercise() throws Exception {
        phase = "launch";
        deadline = SystemClock.elapsedRealtime() + 35000;
        String id = getTargetContext().getPackageName();
        screen = startActivitySync(new Intent().setClassName(id, TARGET + ".MainActivity")
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
        check(screen != null && id.equals(screen.getPackageName()));
        phase = "home";
        await(root -> visible(find(root, "Manjaro Mobile Chat")) && find(root, LOOP) != null);
        checkMode(false);
        phase = "loopback";
        click(LOOP);
        View[] previous = new View[1];
        await(root -> {
            RadioButton option = (RadioButton) find(root, LOOP);
            previous[0] = option;
            return option != null && option.isChecked();
        });
        click("Refresh");
        await(root -> {
            RadioButton option = (RadioButton) find(root, LOOP);
            return option != previous[0] && visible(option) && option.isChecked();
        });
        phase = "relay_notice";
        click(RELAY);
        checkMode(true);
        for (String label : new String[]{"Internet required", DISCLOSURE, DIRECT_NOTICE})
            await(root -> visible(find(root, label)));
        checkInternet(false);
        phase = "peer_notice";
        click(DIRECT);
        checkInternet(true);
        click(DIRECT);
        checkInternet(false);
        phase = "return_local";
        click(LOCAL);
        checkMode(false);
        await(root -> {
            RadioButton option = (RadioButton) find(root, LOOP);
            return visible(option) && option.isChecked();
        });
        phase = "storage";
        checkStorage(true);
    }

    @Override public void onStart() {
        String status = "REFUSED";
        try {
            preflight();
            status = "FAIL";
            exercise();
            phase = "complete";
            status = "PASS";
        } catch (Exception | AssertionError | LinkageError ignored) {
            // Report only a fixed phase. Avoid logging exception text, private paths or view content.
        } finally {
            if (screen != null) runOnMainSync(() -> screen.finish());
        }
        Bundle result = new Bundle();
        result.putString("ui", status);
        result.putString("phase", phase);
        finish("PASS".equals(status) ? Activity.RESULT_OK : Activity.RESULT_CANCELED, result);
    }
}
