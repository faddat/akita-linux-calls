// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import com.google.zxing.BinaryBitmap;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.Result;
import com.google.zxing.client.result.WifiParsedResult;
import com.google.zxing.client.result.WifiResultParser;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;
import java.util.Arrays;

/** Synthetic strings and pixels only. Do not include input or output in failures. */
final class WifiCodeChecks {
    private static final String NAME = "AndroidAP_42";
    private static final String SAMPLE = "Demo 123";

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
    }

    private static String repeat(char value, int count) {
        char[] data = new char[count];
        Arrays.fill(data, value);
        return new String(data);
    }

    private static void roundTrip(String name, String password, String security) throws Exception {
        int[] pixels = WifiCode.render(name, password, security);
        int size = WifiCode.SIZE;
        check(size == 600 && pixels != null && pixels.length == size * size);
        try {
            for (int i = 0; i < pixels.length; i++) {
                check(pixels[i] == 0xff000000 || pixels[i] == 0xffffffff);
                int x = i % size, y = i / size;
                if (x < 32 || y < 32 || x >= size - 32 || y >= size - 32) check(pixels[i] == 0xffffffff);
            }
            Decoder.verify(pixels, size, name, password);
        } finally {
            Arrays.fill(pixels, 0);
        }
    }

    // Keep the optional decoder out of the JVM's class loading path for the off build.
    private static final class Decoder {
        static void verify(int[] pixels, int size, String name, String password) throws Exception {
            Result code = new QRCodeReader().decode(new BinaryBitmap(new HybridBinarizer(
                    new RGBLuminanceSource(size, size, pixels))));
            check(("WIFI:T:WPA;S:" + name + ";P:" + password + ";;").equals(code.getText()));
            WifiParsedResult parsed = new WifiResultParser().parse(code);
            check(parsed != null && "WPA".equals(parsed.getNetworkEncryption()) && !parsed.isHidden());
            check(name.equals(parsed.getSsid()) && password.equals(parsed.getPassword()));
            check(parsed.getEapMethod() == null && parsed.getIdentity() == null);
        }
    }

    public static void main(String[] args) throws Exception {
        if (args.length == 1 && "off".equals(args[0])) {
            check(WifiCode.SIZE == 600 && WifiCode.render(NAME, SAMPLE, "WPA2") == null);
            check(WifiCode.render(null, null, null) == null);
            return;
        }
        check(args.length == 0);
        roundTrip(NAME, SAMPLE, "WPA2");
        roundTrip("Test Phone-2.4", "xY_!@#$+?~-0", "WPA2/WPA3");
        roundTrip("Z", "8letters", "WPA2");
        roundTrip(repeat('x', 32), repeat('y', 63), "WPA2/WPA3");
        for (String mode : new String[]{null, "", "WPA3", "WPA", "OPEN", "wpa2", "WPA2 ", "WPA2;S:other"})
            check(WifiCode.render(NAME, SAMPLE, mode) == null);
        check(WifiCode.render(repeat('n', 33), SAMPLE, "WPA2") == null);
        check(WifiCode.render(NAME, repeat('p', 7), "WPA2") == null);
        check(WifiCode.render(NAME, repeat('p', 64), "WPA2") == null);
        for (String field : new String[]{null, "", " leading", "trailing ", "12345678", "DeAdBeEf", "0xdeadbeef",
                "<unknown ssid>", "fake;H:true", "fake;T:nopass;;", "fake;S:other", "fake;P:other",
                "test\\;pass", "test:pass", "test,pass", "test\"pass", "test\\pass", "test\u0000pass",
                "test\npass", "test\rpass", "test\tpass", "test\u007fpass", "test\u202epass", "testépass"}) {
            check(WifiCode.render(field, SAMPLE, "WPA2") == null);
            check(WifiCode.render(NAME, field, "WPA2/WPA3") == null);
        }
        System.out.println("PASS Wi-Fi QR round trips and manual entry fallback");
    }
}
