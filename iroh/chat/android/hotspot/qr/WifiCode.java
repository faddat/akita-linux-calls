// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.EncodeHintType;
import com.google.zxing.WriterException;
import com.google.zxing.common.BitMatrix;
import com.google.zxing.qrcode.QRCodeWriter;
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel;
import java.util.EnumMap;

/** Local hotspot only. The caller clears the returned pixels after display. */
final class WifiCode {
    static final int SIZE = 600;

    // Leave escaped, non-ASCII and hex-like fields to manual entry. Scanners
    // can disagree about their interpretation. Never trim or rewrite either field.
    private static boolean field(String value, int min, int max) {
        return value != null && value.length() >= min && value.length() <= max
                && !value.startsWith(" ") && !value.endsWith(" ")
                && value.matches("[A-Za-z0-9 ._!@#$+?~-]+")
                && !value.matches("(?:0[xX])?[a-fA-F0-9]+");
    }

    static int[] render(String name, String password, String security) {
        // Both modes permit WPA2 personal. Never advertise an SAE-only AP as WPA.
        if (!("WPA2".equals(security) || "WPA2/WPA3".equals(security))
                || !field(name, 1, 32) || !field(password, 8, 63)) return null;
        EnumMap<EncodeHintType, Object> options = new EnumMap<>(EncodeHintType.class);
        options.put(EncodeHintType.MARGIN, 4);
        options.put(EncodeHintType.ERROR_CORRECTION, ErrorCorrectionLevel.M);
        try {
            String payload = "WIFI:T:WPA;S:" + name + ";P:" + password + ";;";
            BitMatrix code = new QRCodeWriter().encode(payload, BarcodeFormat.QR_CODE, SIZE, SIZE, options);
            int[] pixels = new int[SIZE * SIZE];
            for (int y = 0; y < SIZE; y++)
                for (int x = 0; x < SIZE; x++)
                    pixels[y * SIZE + x] = code.get(x, y) ? 0xff000000 : 0xffffffff;
            code.clear();
            return pixels;
        } catch (WriterException | RuntimeException unavailable) {
            return null;
        }
    }

    private WifiCode() {}
}
