// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

/** Only the single background owner may interact with the Rust library. */
final class Bridge {
    static { System.loadLibrary("mobile_chat"); }

    static native int start(byte[] request);
    static native int command(byte[] request);
    static native byte[] poll();
    static native void stop();

    private Bridge() {}
}
