// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import org.json.JSONObject;

/** Default build. No microphone permission, call signaling or audio adapter. */
final class VoiceFeature {
    static final boolean ENABLED = false;

    static Object[] startFields(Model.Profile profile, String path, String bind, boolean relayVoice) {
        return profile.startFields(path, bind);
    }

    void link(MainActivity activity, Model model, Session session) {}
    void mount(ViewKit ui) {}
    void resume() {}
    void pause() {}
    void permission(int request, String[] names, int[] results) {}
    void control(JSONObject event) {}
    void frame(JSONObject event, long polled) {}
    boolean failedControl(String code) { return false; }
    void clear() {}
}
