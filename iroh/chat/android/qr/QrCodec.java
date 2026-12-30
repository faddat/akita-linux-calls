// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.EncodeHintType;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.ResultPointCallback;
import com.google.zxing.WriterException;
import com.google.zxing.common.BitMatrix;
import com.google.zxing.common.DecoderResult;
import com.google.zxing.common.DetectorResult;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.multi.qrcode.detector.MultiDetector;
import com.google.zxing.qrcode.QRCodeWriter;
import com.google.zxing.qrcode.decoder.Decoder;
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.EnumMap;

/** Only invite strings cross this boundary. No URL resolution or navigation. */
final class QrCodec {
    static final int SIZE = 640, MAX_BYTES = 6 * 1024 * 1024;
    private static final int MAX_SIDE = 4608, MAX_PIXELS = 13000000;
    private static final int DECODE_SIDE = 1600, DECODE_PIXELS = 2000000;

    static byte[] readImage(InputStream input, long size) throws IOException {
        // Only local, bounded, known-length files. Reject pipes and partial provider reads.
        if (size <= 0 || size > MAX_BYTES) return null;
        byte[] bytes = new byte[(int) size];
        for (int offset = 0; offset < bytes.length;) {
            int count = input.read(bytes, offset, bytes.length - offset);
            if (count <= 0) return null;
            offset += count;
        }
        return input.read() == -1 ? bytes : null;
    }

    static int sample(int w, int h) {
        if (w < 64 || h < 64 || w > MAX_SIDE || h > MAX_SIDE || (long) w * h > MAX_PIXELS)
            return 0;
        int factor = 1;
        while (Math.max(w, h) > DECODE_SIDE || (long) w * h > DECODE_PIXELS) {
            w = (w + 1) / 2;
            h = (h + 1) / 2;
            factor *= 2;
        }
        return Math.min(w, h) >= 64 ? factor : 0;
    }

    static boolean valid(String text, Model.Profile mode) {
        if (text == null || text.length() > 256 || mode == null) return false;
        boolean lan = mode == Model.Profile.LAN;
        if (!text.startsWith(mode.prefix)) return false;
        String encoded = text.substring(mode.prefix.length());
        if (!encoded.matches(lan ? "[A-Za-z0-9_-]{72}" : "[A-Za-z0-9_-]{66,251}"))
            return false;
        byte[] bytes;
        try {
            bytes = Base64.getUrlDecoder().decode(encoded);
        } catch (IllegalArgumentException invalid) {
            return false;
        }
        if (!encoded.equals(Base64.getUrlEncoder().withoutPadding().encodeToString(bytes))) return false;
        if (lan) {
            return bytes.length == 54 && (bytes[36] != 0 || bytes[37] != 0)
                    && Model.ipv4((bytes[32] & 255) + "." + (bytes[33] & 255) + "."
                    + (bytes[34] & 255) + "." + (bytes[35] & 255));
        }
        // Only the Rust core has the authoritative configured relay map and peer ID parser.
        return bytes.length > 48 && new String(bytes, 48, bytes.length - 48, StandardCharsets.US_ASCII)
                .matches("https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?[.]relay[.]n0[.]iroh[.]link[.]/");
    }

    static int[] render(String invite, Model.Profile mode) {
        if (!valid(invite, mode)) return null;
        EnumMap<EncodeHintType, Object> options = new EnumMap<>(EncodeHintType.class);
        options.put(EncodeHintType.MARGIN, 4);
        options.put(EncodeHintType.ERROR_CORRECTION, ErrorCorrectionLevel.M);
        try {
            BitMatrix code = new QRCodeWriter().encode(invite, BarcodeFormat.QR_CODE, SIZE, SIZE, options);
            int[] pixels = new int[SIZE * SIZE];
            for (int y = 0; y < SIZE; y++)
                for (int x = 0; x < SIZE; x++)
                    pixels[y * SIZE + x] = code.get(x, y) ? 0xff000000 : 0xffffffff;
            return pixels;
        } catch (WriterException invalid) {
            return null;
        }
    }

    static String decode(int[] pixels, int width, int height, Model.Profile mode) {
        if (pixels == null || sample(width, height) != 1 || pixels.length != width * height) return null;
        try {
            EnumMap<DecodeHintType, Object> hints = new EnumMap<>(DecodeHintType.class);
            hints.put(DecodeHintType.TRY_HARDER, Boolean.TRUE);
            int[] points = {0};
            hints.put(DecodeHintType.NEED_RESULT_POINT_CALLBACK, (ResultPointCallback) point -> {
                // Bound the detector's search even on a dense pattern of false markers.
                if (++points[0] > 32) throw new IllegalArgumentException();
            });
            BinaryBitmap image = new BinaryBitmap(new HybridBinarizer(
                    new RGBLuminanceSource(width, height, pixels)));
            DetectorResult[] codes = new MultiDetector(image.getBlackMatrix()).detectMulti(hints);
            // Reject multiple candidates before a decoder can merge structured append segments.
            if (codes.length != 1) return null;
            DecoderResult result = new Decoder().decode(codes[0].getBits(), hints);
            String text = result.getText();
            return !result.hasStructuredAppend() && valid(text, mode) ? text : null;
        } catch (ReaderException | RuntimeException invalid) {
            return null;
        }
    }

    private QrCodec() {}
}
