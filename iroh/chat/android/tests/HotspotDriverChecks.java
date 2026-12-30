// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.net.wifi.SoftApConfiguration;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;

/** Pure JVM checks. No Wi-Fi service, activity or Android device. */
final class HotspotDriverChecks {
    private static final String NAME = "Local test";
    private static final String SAMPLE = "Demo 123";

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private static String repeat(char value, int count) {
        char[] data = new char[count];
        Arrays.fill(data, value);
        return new String(data);
    }

    private static void modes() {
        check("WPA2".equals(HotspotDriver.security(SoftApConfiguration.SECURITY_TYPE_WPA2_PSK)));
        check("WPA3".equals(HotspotDriver.security(SoftApConfiguration.SECURITY_TYPE_WPA3_SAE)));
        check("WPA2/WPA3".equals(HotspotDriver.security(SoftApConfiguration.SECURITY_TYPE_WPA3_SAE_TRANSITION)));
        for (int mode : new int[]{-1, 999, SoftApConfiguration.SECURITY_TYPE_OPEN,
                SoftApConfiguration.SECURITY_TYPE_WPA3_OWE,
                SoftApConfiguration.SECURITY_TYPE_WPA3_OWE_TRANSITION}) {
            check(HotspotDriver.security(mode) == null);
        }
        for (String label : new String[]{"WPA2", "WPA3", "WPA2/WPA3"})
            check(HotspotDriver.valid(NAME, SAMPLE, label));
        for (String label : new String[]{null, "", "Open", "WPA", "WPA2 ", "WPA2/WPA3\n"})
            check(!HotspotDriver.valid(NAME, SAMPLE, label));
    }

    private static void names() {
        for (String name : new String[]{NAME, "សួស្តី", "Wi-Fi 🌿", "Cafe\u0301", repeat('a', 32), repeat('é', 16),
                "🌏🌏🌏🌏🌏🌏🌏🌏"}) {
            check(name.equals(HotspotDriver.decodeName(name.getBytes(StandardCharsets.UTF_8))));
            check(HotspotDriver.valid(name, SAMPLE, "WPA2"));
        }
        for (String name : new String[]{null, "", " ", " leading", "trailing ", "<unknown ssid>",
                "bad\nname", "bad\tname", "ab\u0000cd", "ab\u007fcd", "ab\u00a0cd", "ab\u200bcd",
                "ab\u202ecd", "ab\u2067cd", "ab\u2028cd", "ab\ufeffcd", "ab\ufffdcd", "a\ud800",
                "\u0301", "\u2800", "\u3164", "\u034f", "ab\ufe0fcd",
                "a\udfff", repeat('a', 33), repeat('é', 17), "🌏🌏🌏🌏🌏🌏🌏🌏x"})
            check(!HotspotDriver.valid(name, SAMPLE, "WPA3"));
        for (byte[] raw : new byte[][]{null, {}, new byte[33], {(byte) 0x80}, {(byte) 0xc0, (byte) 0xaf},
                {(byte) 0xed, (byte) 0xa0, (byte) 0x80}, {(byte) 0xf0, (byte) 0x9f}})
            check(HotspotDriver.decodeName(raw) == null);
    }

    private static void passwords() {
        for (String value : new String[]{repeat('!', 8), repeat('~', 63), "test one"})
            check(HotspotDriver.valid(NAME, value, "WPA2"));
        for (String value : new String[]{null, "", repeat('x', 7), repeat('x', 64), "        ",
                " leading", "trailing ", "test\tone", "test\none", "test\u007fone", "testéone"})
            check(!HotspotDriver.valid(NAME, value, "WPA2/WPA3"));
    }

    public static void main(String[] args) {
        modes();
        names();
        passwords();
        System.out.println("PASS local hotspot credential checks");
    }
}
