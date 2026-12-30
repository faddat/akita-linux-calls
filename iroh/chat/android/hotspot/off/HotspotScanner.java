// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.util.function.Consumer;

/** No camera code or UI in hotspot builds without the live scanner. */
final class HotspotScanner {
    static final boolean ENABLED = false;

    void show(MainActivity owner, ViewKit ui, Consumer<String> result, Consumer<String> notice) {}
    void close() {}
    void resume() {}
    void pause() {}
    void permission(int request, String[] names, int[] results) {}
}
