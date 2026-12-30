// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Bundle;
import android.os.PersistableBundle;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.RadioButton;
import android.widget.RadioGroup;
import android.widget.ScrollView;
import android.widget.TextView;
import org.json.JSONException;
import org.json.JSONObject;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import static android.view.ViewGroup.LayoutParams.MATCH_PARENT;
import static android.view.ViewGroup.LayoutParams.WRAP_CONTENT;
import static org.manjaro.mobile.chat.ViewKit.*;
import static org.manjaro.mobile.chat.Model.Phase.*;
import static org.manjaro.mobile.chat.Model.Profile.*;

public final class MainActivity extends Activity implements Session.Listener {
    private ViewKit ui;
    private final QrFeature qr = new QrFeature();
    private final VoiceFeature voice = new VoiceFeature();
    private final HotspotFeature hotspot = new HotspotFeature();
    private Session session;
    private Model model = new Model();
    private Map<String, String> links = Collections.emptyMap();
    private String selected;
    private int scan;
    private boolean foreground;
    private AlertDialog dialog;
    private TextView notice;
    private EditText editor;
    private LinearLayout bubbles;
    private ScrollView scroll;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(false);
        else getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        ui = new ViewKit(this);
    }

    @Override protected void onStart() {
        super.onStart();
        foreground = true;
        draw();
        refresh();
    }

    @Override protected void onResume() {
        super.onResume();
        hotspot.resume();
        voice.resume();
    }

    @Override protected void onPause() {
        hotspot.pause();
        voice.pause();
        super.onPause();
    }

    @Override public void onConfigurationChanged(android.content.res.Configuration config) {
        hotspot.hide();
        super.onConfigurationChanged(config);
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        hotspot.permission(request, permissions, results);
        voice.permission(request, permissions, results);
    }

    @Override protected void onStop() {
        foreground = false;
        if (!hotspot.engaged() && qr.waiting() && model.phase == OFF && session == null) {
            // Keep the chosen IP through selection or cancellation. Require a fresh scan
            // on return, so a missing address cannot silently switch to another network.
            ++scan;
            if (model.profile == RELAY) model.allowRelayVoice(false);
            resetViews();
            links = Collections.emptyMap();
        } else stop("");
        super.onStop();
    }

    @Override protected void onDestroy() {
        voice.clear();
        hotspot.clear();
        qr.reset();
        super.onDestroy();
    }

    private void redrawSetup() {
        if (foreground && model.phase == OFF) draw();
    }

    @SuppressWarnings("deprecation")
    @Override protected void onActivityResult(int request, int status, Intent data) {
        super.onActivityResult(request, status, data);
        if (foreground && model.phase == OFF && qr.waiting())
            qr.result(this, request, status, data, model.profile, this::redrawSetup);
    }

    private void refresh() {
        if (hotspot.engaged()) return;
        int revision = ++scan;
        Session.scan(this, addresses -> {
            if (!foreground || revision != scan || model.phase != OFF || hotspot.engaged()) return;
            links = addresses;
            selected = Model.addressAfterScan(selected, links.keySet());
            draw();
        });
    }

    private void stop(String explanation) {
        voice.clear();
        qr.reset();
        ++scan;
        if (session != null) session.close();
        session = null;
        if (hotspot.engaged()) {
            hotspot.clear();
            links = Collections.emptyMap();
            selected = null;
        }
        resetViews();
        model = new Model();
        if (foreground) {
            draw();
            show(explanation);
        } else {
            links = Collections.emptyMap();
            selected = null;
        }
    }

    @Override public void failed(String reason) {
        stop(reason(reason));
    }

    @Override public void frame(JSONObject event, long polled) {
        voice.frame(event, polled);
    }

    private void resetViews() {
        hotspot.hide();
        if (editor != null) {
            editor.setText("");
            if (editor.hasFocus()) getSystemService(InputMethodManager.class)
                    .hideSoftInputFromWindow(editor.getWindowToken(), 0);
        }
        if (dialog != null) dialog.dismiss();
        dialog = null;
        notice = null;
        editor = null;
        bubbles = null;
        scroll = null;
        ui.page.removeAllViews();
    }

    private void show(String message) {
        if (notice == null) return;
        notice.setText(message);
        notice.setVisibility(message.isEmpty() ? View.GONE : View.VISIBLE);
    }

    private void notice(LinearLayout box) {
        notice = ui.add(box, ui.label("", 14, JADE, true), 10);
        notice.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        show("");
    }

    private void start() {
        if (!foreground || qr.busy() || hotspot.engaged()
                || !model.canStart(selected, links.keySet())) return;
        openSession(model.profile == LAN ? selected : null);
    }

    private void openSession(String bind) {
        model.start(bind);
        draw();
        session = new Session(this, model.relayVoice());
        session.start(this, model.profile, bind);
    }

    private void nearby() {
        if (!foreground || model.phase != OFF || model.profile != LAN || qr.busy()
                || hotspot.engaged()) return;
        ++scan;
        qr.reset();
        hotspot.begin(this, this::redrawSetup, this::stop);
    }

    private void connect() {
        if (model.phase != READY) return;
        String invite = model.ticket(editor.getText().toString());
        if (invite == null) {
            show("Use a complete " + model.profile.label + " invite. Stop sharing to change modes.");
            return;
        }
        model.dial();
        draw();
        session.command("connect", "invite", invite);
    }

    private void respond(boolean yes, String expected) {
        if (model.phase != REQUEST || !model.peer.equals(expected)) return;
        if (yes) model.accept(); else model.ending();
        draw();
        session.command(yes ? "accept" : "decline", "peer", expected);
    }

    private void disconnect() {
        if (model.phase == ENDING) return;
        voice.clear();
        model.ending();
        draw();
        session.command("disconnect");
    }

    private void send() {
        if (model.phase != CHAT) return;
        String text = Model.text(editor.getText().toString());
        if (text == null) { show(reason("invalid_text")); return; }
        if (!model.canSend()) { show("Waiting for delivery. Try again shortly."); return; }
        int tag = model.send(text);
        editor.setText("");
        show("");
        renderMessages(true);
        session.command("send", "text", text, "tag", tag);
    }

    private static String required(JSONObject obj, String key) throws JSONException {
        Object value = obj.get(key);
        if (!(value instanceof String)) throw new JSONException("schema");
        return (String)value;
    }

    private static int tag(JSONObject obj) throws JSONException {
        Object value = obj.get("tag");
        if (!(value instanceof Integer) || (Integer)value <= 0) throw new JSONException("tag");
        return (Integer)value;
    }

    @Override public void events(List<JSONObject> batch) {
        boolean redraw = false, changed = false, received = false;
        String hint = "";
        try {
            for (JSONObject event : batch) {
                Model.Phase before = model.phase;
                switch (required(event, "type")) {
                    case "ready":
                        if (model.profile == RELAY) {
                            if (event.has("addr") || !"relay".equals(required(event, "profile")))
                                throw new JSONException("profile");
                            model.readyRelay(required(event, "id"), required(event, "relay"),
                                    required(event, "invite"));
                        } else {
                            if (event.has("relay") || (event.has("profile")
                                    && !"lan".equals(required(event, "profile"))))
                                throw new JSONException("profile");
                            model.ready(required(event, "id"), required(event, "addr"),
                                    required(event, "invite"));
                        }
                        break;
                    case "connecting": case "incoming":
                        model.pin(required(event, "peer"), "incoming".equals(event.getString("type")));
                        redraw = true;
                        break;
                    case "connected":
                        model.connected(required(event, "peer"));
                        if (model.phase != ENDING) voice.link(this, model, session);
                        break;
                    case "voice": voice.control(event); break;
                    case "message":
                        received |= model.incoming(required(event, "peer"), required(event, "text"), tag(event));
                        changed = true;
                        break;
                    case "delivered": model.delivered(tag(event)); changed = true; break;
                    case "disconnected":
                        voice.clear();
                        model.disconnected();
                        hint = reason(required(event, "reason"));
                        break;
                    case "error":
                        String code = required(event, "code");
                        if (model.shouldStop(code) || voice.failedControl(code)) { failed(code); return; }
                        model.rejected();
                        hint = reason(code);
                        break;
                    case "stopped": stop("Sharing stopped."); return;
                    default: break;
                }
                redraw |= before != model.phase;
            }
            if (redraw) draw();
            else if (changed && model.phase == CHAT) renderMessages(received);
            if (!hint.isEmpty()) show(hint);
        } catch (JSONException | IllegalStateException e) {
            failed("protocol");
        }
    }

    private String reason(String code) {
        switch (code) {
            case "invalid_invite": return "Paste a complete invite from your friend.";
            case "self_peer": return "That’s your own invite. Ask for your friend’s invite.";
            case "invalid_text": return "Use nonblank text up to 4,096 UTF-8 bytes. Only tabs and line breaks are allowed as controls.";
            case "invalid_tag": case "invalid_command": return "That action failed. Please try again.";
            case "not_connected": case "wrong_peer": return "This request is no longer active.";
            case "identity_failed": return "Couldn’t open the private identity on this device.";
            case "bind_failed": return "Can’t use that address. Refresh and choose an active link.";
            case "relay_unavailable": return "The relay is unavailable. Check your Internet connection and start again.";
            case "relay_lost": return "Relay connection lost. Sharing stopped and messages cleared.";
            case "invalid_start":
                if (VoiceFeature.ENABLED && model.relayVoice())
                    return "Relay calls couldn’t start. Check your connection or rebuild the app with "
                            + "a matching relay voice core. Leave test calls off for text chat.";
                return "Chat couldn’t start. Check your connection and try again.";
            case "queue_failed": return "Chat stopped because an action couldn’t be queued.";
            case "voice_stopped": return "Chat stopped because call status couldn’t be confirmed.";
            case "cancelled": return "Connection cancelled.";
            case "declined": return "Request declined.";
            case "ended": return "Chat ended. Messages cleared.";
            case "timeout": return "Request expired. Try connecting again.";
            case "unreachable": return "Can’t reach your friend. Check the network and invite.";
            case "lost": return "Connection lost. Messages cleared.";
            case "busy": return "The other device is busy. Try again shortly.";
            case "protocol": return "Chat stopped because the connection couldn’t be verified.";
            default: return "Something went wrong. Try connecting again.";
        }
    }

    private void header(String status, String action, View.OnClickListener listener) {
        LinearLayout row = ui.add(ui.page, ui.row(), 0);
        ImageView mark = new ImageView(this);
        mark.setImageResource(R.drawable.brand);
        ui.add(row, mark, ui.dp(38), ui.dp(38), 0, 0, 0);
        LinearLayout title = ui.add(row, ui.column(), 0, WRAP_CONTENT, 1, 0, 10);
        ui.add(title, ui.label(getString(R.string.app_name), 18, WHITE, true), 0);
        String line = model.phase == OFF ? status
                : (hotspot.engaged() ? "Hotspot" : model.profile.label) + " · " + status;
        ui.add(title, ui.label(line, 13, model.phase == OFF ? MUTED : JADE, true), 4);
        if (action != null)
            ui.add(row, ui.button(action, false, listener), WRAP_CONTENT, WRAP_CONTENT, 0, 0, 8);
    }

    private void draw() {
        resetViews();
        switch (model.phase) {
            case OFF: home(); break;
            case STARTING:
                header("Starting…", "Cancel", v -> stop(""));
                ui.note(ui.body(), model.profile == RELAY ? "Connecting to n0’s public relay…"
                        : "Opening a private endpoint on " + model.address + "…", 24);
                break;
            case READY: lobby(); break;
            case CHAT: chat(); break;
            default: request();
        }
    }

    private void mode(LinearLayout row, String label, Model.Profile choice, int gap) {
        boolean selectedMode = model.profile == choice;
        Button toggle = ui.button(label, selectedMode, v -> {
            if (model.phase != OFF || model.profile == choice || hotspot.engaged()) return;
            qr.reset();
            model.select(choice);
            draw();
        });
        toggle.setSelected(selectedMode);
        ui.add(row, toggle, 0, WRAP_CONTENT, 1, 0, gap);
    }

    private void home() {
        if (hotspot.engaged()) {
            header("Nearby hotspot", "Stop", v -> stop(hotspot.stopMessage()));
            hotspot.panel(ui, ui.body(), address -> {
                if (foreground && hotspot.engaged() && model.phase == OFF && model.profile == LAN)
                    openSession(address);
            });
            return;
        }
        header("Offline", null, null);
        LinearLayout page = ui.body();
        notice(page);
        ui.add(page, ui.label("Choose a connection", 26, WHITE, true), 18);
        LinearLayout choices = ui.add(page, ui.row(), 16);
        mode(choices, "Local network", LAN, 0);
        mode(choices, "Internet relay", RELAY, 8);
        boolean relay = model.profile == RELAY;
        if (relay) {
            LinearLayout consent = ui.card(page);
            ui.add(consent, ui.label("Internet required", 18, WHITE, true), 0);
            ui.note(consent, "Choose this mode on both devices to chat across networks. It uses a separate identity.", 10);
            ui.note(consent, "n0’s public relay can see your IP address, relay ID, and the timing and volume of traffic. Message content is end-to-end encrypted.", 12);
            ui.note(consent, "This device contacts n0 only when you tap Start Internet relay.", 12);
            if (VoiceFeature.ENABLED) {
                CheckBox calls = ui.add(consent, new CheckBox(this), 12);
                calls.setText("Allow test calls over relay");
                calls.setTextColor(WHITE);
                calls.setTextSize(15);
                calls.setMinHeight(ui.dp(48));
                calls.setButtonTintList(ColorStateList.valueOf(JADE));
                calls.setSaveEnabled(false);
                calls.setChecked(model.relayVoice());
                calls.setOnClickListener(v -> {
                    if (v.isAttachedToWindow() && foreground && model.phase == OFF
                            && model.profile == RELAY && !hotspot.engaged())
                        model.allowRelayVoice(calls.isChecked());
                });
                ui.note(consent, "Beta · Text only unless both people opt in for this share. "
                        + "Calls use data on n0’s public development service. The relay sees IP addresses, "
                        + "IDs, timing and traffic sizes. Call audio is end-to-end encrypted.", 4);
            }
        } else {
            ui.note(page, "Use a local address to chat with a friend on the same network.", 14);
            if (HotspotFeature.ENABLED && !qr.busy()) {
                ui.add(page, ui.button("Nearby hotspot", false, v -> nearby()), 12);
                ui.note(page, "No router? Host a Wi-Fi network for nearby devices.", 6);
            }
            addresses(page);
        }
        Button button = ui.add(page, ui.button(relay ? "Start Internet relay" : "Start sharing",
                true, v -> start()), 20);
        button.setEnabled(!qr.busy() && model.canStart(selected, links.keySet()));
        button.setAlpha(button.isEnabled() ? 1f : 0.5f);
        if (VoiceFeature.ENABLED && !relay) ui.note(page,
                "Voice calls are optional. Use a headset and keep this app open. "
                + "Calls can’t reach phone numbers or emergency services.", 12);
        qr.setup(this, ui, page, model.profile, this::redrawSetup);
        ui.note(page, "You choose who can connect. Leaving the app stops sharing and clears the chat.", 16);
    }

    private void addresses(LinearLayout page) {
        LinearLayout panel = ui.card(page);
        LinearLayout row = ui.add(panel, ui.row(), 0);
        ui.add(row, ui.label("Local address", 18, WHITE, true), 0, WRAP_CONTENT, 1, 0, 0);
        ui.add(row, ui.button("Refresh", false, v -> refresh()), WRAP_CONTENT, WRAP_CONTENT, 0, 0, 8);
        RadioGroup choices = ui.add(panel, new RadioGroup(this), 8);
        if (links.isEmpty()) ui.note(panel, "Tap Refresh to check active links.", 8);
        else if (!model.canStart(selected, links.keySet()))
            ui.note(panel, "Your previous address is unavailable. Select a local address to continue.", 8);
        for (Map.Entry<String, String> item : links.entrySet()) {
            RadioButton option = new RadioButton(this);
            option.setId(View.generateViewId());
            option.setText(item.getValue() + "   " + item.getKey());
            option.setTextColor(WHITE);
            option.setTextSize(15);
            option.setButtonTintList(ColorStateList.valueOf(JADE));
            option.setMinHeight(ui.dp(50));
            option.setPadding(ui.dp(6), ui.dp(6), 0, ui.dp(6));
            choices.addView(option);
            option.setChecked(item.getKey().equals(selected));
            option.setOnClickListener(v -> {
                if (!v.isAttachedToWindow() || model.phase != OFF || model.profile != LAN) return;
                boolean needsChoice = !model.canStart(selected, links.keySet());
                selected = item.getKey();
                if (needsChoice) draw();
            });
        }
        if (links.size() == 1) ui.note(panel, "No local link found. Join Wi-Fi and refresh.", 8);
        if (!links.isEmpty()) ui.note(panel, "Loopback reaches this device only.", 8);
    }

    private void lobby() {
        header("Sharing", "Stop", v -> stop("Sharing stopped."));
        LinearLayout page = ui.body();
        notice(page);
        hotspot.details(ui, page);
        LinearLayout mine = ui.card(page);
        ui.add(mine, ui.label("Invite a friend", 21, WHITE, true), 0);
        ui.note(mine, model.profile == RELAY ? "n0 relay · " + model.relayHost : model.address, 6);
        if (QrFeature.ENABLED) {
            LinearLayout actions = ui.add(mine, ui.row(), 16);
            ui.add(actions, ui.button("Copy invite", true, v -> copyInvite()), 0, WRAP_CONTENT, 1, 0, 0);
            ui.add(actions, ui.button("Show QR", false, v -> {
                if (!foreground || model.phase != READY || (dialog != null && dialog.isShowing())) return;
                dialog = QrFeature.display(this, ui, model);
                if (dialog == null) show("Couldn’t display this invite. Use Copy invite instead.");
            }), 0, WRAP_CONTENT, 1, 0, 8);
        } else ui.add(mine, ui.button("Copy invite", true, v -> copyInvite()), 16);
        ui.note(mine, "Keep this app visible. Switching to another full-screen app ends sharing "
                + "and expires this invite.", 12);
        identity(mine, model.profile == RELAY ? "Your full relay ID" : "Your full ID", model.local);
        LinearLayout theirs = ui.card(page);
        ui.add(theirs, ui.label("Have an invite?", 19, WHITE, true), 0);
        editor = ui.add(theirs, ui.field("Paste your friend’s invite", false), 14);
        hotspot.scanner(ui, theirs, editor, model, this::show);
        if (QrFeature.ENABLED) show(qr.fill(model, editor));
        editor.setOnEditorActionListener((v, action, event) -> {
            if (action != EditorInfo.IME_ACTION_GO) return false;
            connect();
            return true;
        });
        ui.add(theirs, ui.button("Connect", false, v -> connect()), 12);
    }

    private void copyInvite() {
        try {
            ClipData data = ClipData.newPlainText("Private chat invite", model.invite);
            PersistableBundle extras = new PersistableBundle();
            extras.putBoolean("android.content.extra.IS_SENSITIVE", true);
            data.getDescription().setExtras(extras);
            getSystemService(ClipboardManager.class).setPrimaryClip(data);
            show("Invite copied to the clipboard.");
        } catch (RuntimeException e) {
            show("Couldn’t copy the invite.");
        }
    }

    private void identity(LinearLayout parent, String title, String id) {
        ui.add(parent, ui.label(title, 14, MUTED, true), 14);
        TextView full = ui.add(parent, ui.label(id, 14, WHITE, false), 6);
        full.setTypeface(Typeface.MONOSPACE);
        full.setTextDirection(View.TEXT_DIRECTION_LTR);
        full.setContentDescription(title + " " + id);
    }

    private void request() {
        String displayed = model.peer;
        boolean waiting = model.phase == DIALING;
        boolean incoming = model.phase == REQUEST;
        boolean verify = model.phase == VERIFY;
        String label = incoming ? "Incoming request" : verify ? "Compare IDs"
                : waiting ? "Connecting…" : model.phase == ACCEPTING ? "Accepting…" : "Disconnecting…";
        header("Sharing", "Stop", v -> stop("Sharing stopped."));
        LinearLayout page = ui.body();
        notice(page);
        ui.add(page, ui.label(label, 26, WHITE, true), 20);
        if (!model.peer.isEmpty() && model.phase != ENDING) {
            ui.note(page, "Compare every character of these IDs with your friend over a separate trusted channel.", 10);
            LinearLayout panel = ui.card(page);
            identity(panel, "Their full ID", model.peer);
            identity(panel, "Your full ID", model.local);
        }
        if (incoming) {
            ui.add(page, ui.button("IDs match · Accept", true, v -> respond(true, displayed)), 18);
            ui.add(page, ui.button("Decline", false, v -> respond(false, displayed)), 10);
        } else if (verify) {
            ui.add(page, ui.button("IDs match · Open chat", true, v -> {
                if (model.phase != VERIFY || !displayed.equals(model.peer)) return;
                model.verified();
                draw();
            }), 18);
            ui.add(page, ui.button("Disconnect", false, v -> disconnect()), 10);
        } else if (waiting) {
            ui.note(page, "Waiting for your friend to accept.", 14);
            ui.add(page, ui.button("Cancel request", false, v -> disconnect()), 16);
        }
    }

    private void chat() {
        header("Connected", "End chat", v -> disconnect());
        LinearLayout row = ui.add(ui.page, ui.row(), 8);
        String peer = model.peer.substring(0, 8) + "…" + model.peer.substring(56);
        ui.add(row, ui.label(peer, 14, MUTED, false), 0, WRAP_CONTENT, 1, 0, 0)
                .setTypeface(Typeface.MONOSPACE);
        ui.add(row, ui.button("View IDs", false, v -> {
            LinearLayout ids = ui.column();
            ids.setPadding(ui.dp(20), 0, ui.dp(20), ui.dp(18));
            identity(ids, "Their full ID", model.peer);
            identity(ids, "Your full ID", model.local);
            ScrollView panel = new ScrollView(this);
            panel.addView(ids);
            dialog = new AlertDialog.Builder(this).setTitle("Compare IDs").setView(panel)
                    .setPositiveButton("Done", null).show();
        }), WRAP_CONTENT, WRAP_CONTENT, 0, 0, 4);
        voice.mount(ui);
        scroll = new ScrollView(this);
        bubbles = ui.content(scroll);
        notice(ui.page);
        LinearLayout compose = ui.add(ui.page, ui.row(), 10);
        editor = ui.add(compose, ui.field("Message", true), 0, WRAP_CONTENT, 1, 0, 0);
        ui.add(compose, ui.button("Send", true, v -> send()), WRAP_CONTENT, WRAP_CONTENT, 0, 0, 8);
        renderMessages(true);
    }

    private void renderMessages(boolean jump) {
        boolean nearBottom = !scroll.canScrollVertically(1);
        bubbles.removeAllViews();
        String info = model.trimmed ? "Showing the latest " + Model.HISTORY + " messages."
                : "Messages clear when the chat ends. Delivered means received by the other device.";
        TextView top = ui.note(bubbles, info, 4);
        top.setGravity(Gravity.CENTER);
        top.setTextSize(13);
        for (Model.Message item : model.messages) {
            LinearLayout line = ui.add(bubbles, ui.row(), 10);
            line.setGravity(item.mine ? Gravity.END : Gravity.START);
            line.setPadding(item.mine ? ui.dp(38) : 0, 0, item.mine ? 0 : ui.dp(38), 0);
            LinearLayout bubble = ui.add(line, ui.column(), WRAP_CONTENT, WRAP_CONTENT, 0, 0, 0);
            bubble.setPadding(ui.dp(14), ui.dp(10), ui.dp(14), ui.dp(10));
            bubble.setBackground(ui.shape(item.mine ? 0xff155348 : SECONDARY, 17, 0));
            ui.add(bubble, ui.label(item.text, 16, WHITE, false), 0);
            if (item.mine) {
                String progress = item.delivered ? "Delivered" : "Sending…";
                ui.add(bubble, ui.label(progress, 12, 0xffa3efd9, false), 4).setGravity(Gravity.END);
            }
        }
        if (jump && nearBottom) {
            ScrollView target = scroll;
            target.post(() -> target.scrollTo(0, target.getChildAt(0).getHeight()));
        }
    }
}
