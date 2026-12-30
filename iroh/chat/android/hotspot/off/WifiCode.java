// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

/** Manual entry for builds without the QR library. */
final class WifiCode {
    static final int SIZE = 600;

    static int[] render(String name, String password, String security) {
        return null;
    }

    private WifiCode() {}
}
