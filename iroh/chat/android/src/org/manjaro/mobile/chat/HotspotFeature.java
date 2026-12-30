// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.widget.EditText;
import android.widget.LinearLayout;
import java.util.function.Consumer;

/** Standard builds never request a Wi-Fi hotspot or nearby-device access. */
final class HotspotFeature {
    static final boolean ENABLED = false;
    static boolean eligible(String name) { return false; }
    boolean engaged() { return false; }
    void begin(MainActivity activity, Runnable changed, Consumer<String> stopped) {}
    void resume() {}
    void pause() {}
    void permission(int request, String[] names, int[] results) {}
    void clear() {}
    void panel(ViewKit ui, LinearLayout page, Consumer<String> start) {}
    void details(ViewKit ui, LinearLayout page) {}
    void scanner(ViewKit ui, LinearLayout parent, EditText field, Model state, Consumer<String> notice) {}
    String stopMessage() { return ""; }
    void hide() {}
}
