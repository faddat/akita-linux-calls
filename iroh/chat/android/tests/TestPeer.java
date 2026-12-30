// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

/** A second DSO with independent, hidden Rust globals. Included only in tests. */
final class TestPeer {
    static { System.loadLibrary("mm_test_peer"); }

    static native int start(byte[] request);
    static native int command(byte[] request);
    static native byte[] poll();
    static native void stop();

    private TestPeer() {}
}
