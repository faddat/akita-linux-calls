// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

/** Main-thread state. No URI, image or invite is stored in instance-state bundles. */
final class QrGate {
    private static int next = 0x5100;
    private int active;
    private long until;
    private boolean decoding;
    private Model.Profile mode;
    private String pending;

    boolean busy() { return active != 0; }
    boolean waiting() { return busy() && !decoding; }
    boolean loaded() { return pending != null; }
    Model.Profile profile() { return mode; }
    boolean matches(int request) { return busy() && active == request; }

    int launch(Model.Profile profile, long now) {
        if (busy() || loaded() || profile == null || next > 0xffff) return 0;
        mode = profile;
        active = next++;
        until = now + 120000;
        return active;
    }

    boolean read(int request, Model.Profile profile, long now) {
        if (!matches(request) || !waiting()) return false;
        if (profile != mode || now >= until) { clear(); return false; }
        decoding = true;
        until = now + 15000;
        return true;
    }

    boolean finish(int request, Model.Profile profile, long now, String text) {
        if (!matches(request) || !decoding) return false;
        if (profile != mode || now >= until || !QrCodec.valid(text, mode)) {
            clear();
            return false;
        }
        pending = text;
        active = 0;
        decoding = false;
        return true;
    }

    String consume(Model model, boolean empty) {
        String value = empty && model.phase == Model.Phase.READY && model.profile == mode
                ? pending : null;
        clear();
        return value;
    }

    void clear() {
        active = 0;
        decoding = false;
        mode = null;
        pending = null;
    }
}
