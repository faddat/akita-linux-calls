// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.Manifest;
import android.content.pm.PackageManager;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.widget.EditText;
import android.widget.LinearLayout;
import java.net.SocketException;
import java.util.Base64;
import java.util.Locale;
import java.util.Map;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;
import java.util.function.Consumer;

/** Foreground-only Android 13+ local network. All state changes run on the UI thread. */
final class HotspotFeature {
    static final boolean ENABLED = true;
    static final int PERMISSION = 0x2800;
    // Do not recycle a prompt ID after the activity is recreated. The scanner
    // uses 0x3100 to 0x3fff and voice starts at 0x4000.
    private static int nextPermission = PERMISSION;
    private static final String NEARBY = Manifest.permission.NEARBY_WIFI_DEVICES;
    private static final String NETWORK_LOST = "The hotspot address changed or became unavailable. Sharing stopped.";
    private static final String DENIED = "Nearby devices permission is needed to host Wi-Fi.";
    private static final String EXPIRED = "The temporary hotspot session expired.";
    private static final Executor IO = Executors.newSingleThreadExecutor();

    interface Snapshots { void take(Consumer<Map<String, String>> done); }

    private enum Stage { OFF, INTRO, PROMPT, GRANTED, BASELINE, WAITING, FINDING, READY, CHECKING, SHARING }
    private Stage stage = Stage.OFF;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final HotspotDriver driver;
    private final Snapshots snapshots;
    private final WifiDetails sheet = new WifiDetails();
    private final HotspotScanner scanner = new HotspotScanner();
    private MainActivity activity;
    private Runnable changed;
    private Consumer<String> stopped;
    private int epoch, sample, prompt;
    private boolean resumed;
    private long expires;
    private HotspotDriver.Lease lease;
    private Map<String, String> before;
    private String address, adapter;

    HotspotFeature() { this(new HotspotDriver(), null); }

    HotspotFeature(HotspotDriver driver, Snapshots snapshots) {
        this.driver = driver;
        this.snapshots = snapshots != null ? snapshots : done -> IO.execute(() -> {
            try {
                Map<String, String> found = HotspotAddress.snapshot();
                main.post(() -> done.accept(found));
            } catch (SocketException | RuntimeException unavailable) {
                main.post(() -> done.accept(null));
            }
        });
    }

    static boolean eligible(String name) { return HotspotAddress.eligible(name); }
    boolean engaged() { return stage != Stage.OFF; }
    String stopMessage() {
        if (stage == Stage.WAITING) return "Setup cancelled. A late hotspot start will be released.";
        return lease == null ? "Setup cancelled." : "Released this app’s hotspot request.";
    }
    void hide() { sheet.hide(); scanner.close(); }
    void pause() { resumed = false; sheet.hide(); scanner.pause(); }

    void resume() {
        resumed = true;
        if (stage == Stage.GRANTED) prepare();
        else if (expires != 0) check();
        if (stage == Stage.SHARING) scanner.resume();
    }

    void clear() {
        stage = Stage.OFF;
        ++epoch;
        ++sample;
        prompt = 0;
        expires = 0;
        main.removeCallbacksAndMessages(null);
        hide();
        activity = null;
        changed = null;
        stopped = null;
        before = null;
        address = adapter = null;
        HotspotDriver.Lease release = lease;
        lease = null;
        if (release != null) release.close();
    }

    private void finish(String reason) {
        if (engaged()) stopped.accept(reason); // MainActivity closes chat, then clears us.
    }

    void begin(MainActivity owner, Runnable redraw, Consumer<String> end) {
        if (engaged() || !resumed) return;
        activity = owner;
        changed = redraw;
        stopped = end;
        stage = Stage.INTRO;
        changed.run();
    }

    private boolean allowed() {
        return activity != null && activity.checkSelfPermission(NEARBY) == PackageManager.PERMISSION_GRANTED;
    }

    private void create() {
        if (stage != Stage.INTRO || !resumed) return;
        if (allowed()) {
            prepare();
        } else if (nextPermission >= 0x3100) {
            finish(DENIED);
        } else {
            stage = Stage.PROMPT;
            prompt = nextPermission++;
            changed.run();
            try {
                activity.requestPermissions(new String[]{NEARBY}, prompt);
            } catch (RuntimeException denied) { finish(DENIED); }
        }
    }

    void permission(int request, String[] names, int[] results) {
        if (stage == Stage.SHARING && request >= 0x3100 && request < 0x4000 && check())
            scanner.permission(request, names, results);
        if (stage != Stage.PROMPT || request != prompt) return;
        prompt = 0;
        if (names == null || names.length != 1 || !NEARBY.equals(names[0])
                || results == null || results.length != 1 || results[0] != PackageManager.PERMISSION_GRANTED) {
            finish(DENIED);
            return;
        }
        stage = Stage.GRANTED;
        if (resumed) prepare();
    }

    private boolean check() {
        if (!engaged()) return false;
        if (!allowed()) finish(DENIED);
        else if (SystemClock.elapsedRealtime() >= expires) finish(EXPIRED);
        else return true;
        return false;
    }

    private void prepare() {
        if (!allowed()) { finish(DENIED); return; }
        stage = Stage.BASELINE;
        expires = SystemClock.elapsedRealtime() + 20000;
        int token = epoch;
        changed.run();
        main.postDelayed(() -> {
            if (token == epoch && address == null)
                finish("No new hotspot address. Disconnect from existing Wi-Fi and retry, "
                        + "or use a separate access point.");
        }, 20000);
        snapshots.take(map -> {
            if (token != epoch || stage != Stage.BASELINE || !check()) return;
            if (map == null || !resumed) { finish(NETWORK_LOST); return; }
            before = map;
            stage = Stage.WAITING;
            driver.request(activity, new HotspotDriver.Listener() {
                public void failed(String reason) { if (token == epoch) finish(reason); }
                public void stopped() { failed("Android stopped this hotspot."); }
                public void started(HotspotDriver.Lease active) {
                    if (token != epoch || stage != Stage.WAITING || !check()) {
                        active.close();
                        return;
                    }
                    lease = active;
                    stage = Stage.FINDING;
                    inspect(null);
                }
            });
        });
    }

    private void inspect(Consumer<String> start) {
        if (lease == null || !check()) return;
        int ticket = ++sample;
        // Stop even if the platform's network enumeration stops returning.
        main.postDelayed(() -> { if (ticket == sample) finish(NETWORK_LOST); }, 6000);
        snapshots.take(map -> {
            if (ticket != sample || !check()) return;
            ++sample;
            if (map == null) { finish(NETWORK_LOST); return; }
            if (stage == Stage.FINDING) {
                address = HotspotAddress.candidate(before, map);
                if (address != null) {
                    adapter = map.get(address);
                    stage = Stage.READY;
                    expires = SystemClock.elapsedRealtime() + 30 * 60_000;
                    changed.run();
                }
            } else if (!HotspotAddress.retained(before, map, address, adapter)) {
                finish(NETWORK_LOST);
                return;
            }
            int token = sample;
            main.postDelayed(() -> {
                if (token == sample) inspect(null);
            }, address == null ? 500 : 2000);
            if (start != null && stage == Stage.CHECKING) {
                if (!resumed) { finish(NETWORK_LOST); return; }
                stage = Stage.SHARING;
                start.accept(address);
            }
        });
    }

    void panel(ViewKit ui, LinearLayout page, Consumer<String> start) {
        if (stage == Stage.INTRO) {
            ui.add(page, ui.label("Host a nearby network", 25, ViewKit.WHITE, true), 18);
            ui.note(page, "Connect a friend directly over Wi-Fi without a router or Internet. "
                    + "Starting a hotspot may interrupt your current Wi-Fi connection.", 16);
            LinearLayout card = ui.card(page);
            ui.add(card, ui.label("Before you start", 18, ViewKit.WHITE, true), 0);
            ui.note(card, "Allow Nearby devices when Android asks. Only show the Wi-Fi password "
                    + "to someone you trust.", 10);
            ui.note(card, "Keep this app visible. Tap Stop or leave the app to release its request. "
                    + "Other apps can share the same hotspot and keep it running.", 10);
            ui.note(page, "This chat session lasts up to 30 minutes.", 12);
            ui.add(page, ui.button("Create hotspot", true, v -> {
                if (v.isAttachedToWindow()) create();
            }), 20);
        } else if (stage == Stage.READY) {
            ui.add(page, ui.label("Connect a friend", 25, ViewKit.WHITE, true), 18);
            LinearLayout card = ui.card(page);
            ui.add(card, ui.label("1   Join Wi-Fi", 18, ViewKit.WHITE, true), 0);
            ui.note(card, "Show the Wi-Fi details to a friend. On their device, join the network "
                    + "and stay connected even if it says there’s no Internet.", 10);
            details(ui, card);
            LinearLayout confirm = ui.card(page);
            ui.add(confirm, ui.label("2   Share a chat invite", 18, ViewKit.WHITE, true), 0);
            ui.note(confirm, "If your friend’s Wi-Fi settings show a router or gateway, "
                    + "check that its address matches the one below. Stop if it differs.", 10);
            ui.add(confirm, ui.label(adapter + "   " + address, 17, ViewKit.JADE, true), 10);
            ui.note(confirm, "Choose Local network on the other device. Use the next QR code or "
                    + "invite to connect. Check both full IDs before accepting.", 10);
            ui.add(confirm, ui.button("Start sharing", true, v -> {
                if (!v.isAttachedToWindow() || !resumed || stage != Stage.READY || !check()) return;
                stage = Stage.CHECKING;
                changed.run();
                inspect(start);
            }), 14);
        } else {
            ui.add(page, ui.label("Nearby Wi-Fi", 25, ViewKit.WHITE, true), 18);
            ui.note(page, stage == Stage.PROMPT ? "Waiting for permission…"
                    : stage == Stage.CHECKING ? "Checking the hotspot address…"
                    : "Waiting for Android and a new local Wi-Fi address…", 16);
        }
    }

    private static boolean friend(String value, Model state) {
        if (value == null || !value.matches("mm1[.][A-Za-z0-9_-]{72}")) return false;
        byte[] raw = Base64.getUrlDecoder().decode(value.substring(4));
        if ((raw[32] & 255) == 127 || (raw[36] == 0 && raw[37] == 0)) return false;
        StringBuilder id = new StringBuilder(64);
        for (int i = 0; i < 32; i++) id.append(String.format(Locale.ROOT, "%02x", raw[i] & 255));
        return !id.toString().equals(state.local);
    }

    void scanner(ViewKit ui, LinearLayout parent, EditText field, Model state, Consumer<String> notice) {
        if (!HotspotScanner.ENABLED || stage != Stage.SHARING) return;
        int token = epoch;
        ui.add(parent, ui.button("Scan friend’s QR", false, v -> {
            if (token != epoch || !resumed || !v.isAttachedToWindow() || stage != Stage.SHARING
                    || state.phase != Model.Phase.READY || !check()) return;
            if (field.length() != 0) {
                notice.accept("Clear the invite before scanning another one.");
                return;
            }
            scanner.show(activity, ui, value -> {
                if (token != epoch || !resumed || !field.isAttachedToWindow() || stage != Stage.SHARING
                        || state.phase != Model.Phase.READY || !check()) return;
                if (field.length() != 0 || !friend(value, state)) {
                    notice.accept("Use your friend’s local chat QR with an empty field.");
                    return;
                }
                field.setText(value);
                notice.accept("Chat invite filled in. Check it before you tap Connect.");
            }, notice);
        }), 12);
    }

    void details(ViewKit ui, LinearLayout parent) {
        if (stage != Stage.READY && stage != Stage.SHARING) return;
        ui.add(parent, ui.button("Show Wi-Fi details", false, v -> {
            if (v.isAttachedToWindow() && resumed && lease != null && check())
                sheet.show(activity, ui, lease);
        }), 12);
    }
}
