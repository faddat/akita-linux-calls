// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.nio.ByteBuffer;

/** Camera2 Y plane to an upright, opaque grayscale frame shared by preview and decoder. */
final class ScanFrame {
    final int width, height;
    final int[] pixels;

    private ScanFrame(int width, int height) {
        this.width = width;
        this.height = height;
        pixels = new int[width * height];
    }

    static int score(int w, int h) {
        if (Math.min(w, h) < 240 || Math.max(w, h) > 1280 || (long) w * h > 921600)
            return Integer.MAX_VALUE;
        return Math.abs(w * h - 640 * 480);
    }

    static int rotation(int sensor, int display) {
        if (!quarterTurn(sensor) || !quarterTurn(display)) throw new IllegalArgumentException();
        // Rear-facing only. Both angles here are in degrees.
        return (sensor - display + 360) % 360;
    }

    private static boolean quarterTurn(int degrees) {
        return degrees >= 0 && degrees < 360 && degrees % 90 == 0;
    }

    static ScanFrame read(ByteBuffer data, int width, int height, int rowStride, int pixelStride,
                          int x, int y, int w, int h, int rotation) {
        if (data == null || score(width, height) == Integer.MAX_VALUE || !quarterTurn(rotation)
                || x < 0 || y < 0 || w < 64 || h < 64 || w > width - x || h > height - y
                || pixelStride < 1 || pixelStride > 4 || rowStride < (width - 1) * pixelStride + 1)
            throw new IllegalArgumentException();
        long last = (long) (y + h - 1) * rowStride + (long) (x + w - 1) * pixelStride;
        if (last >= data.remaining()) throw new IllegalArgumentException();

        boolean swap = rotation == 90 || rotation == 270;
        ScanFrame out = new ScanFrame(swap ? h : w, swap ? w : h);
        int start = data.position() + y * rowStride + x * pixelStride;
        for (int row = 0; row < h; row++) {
            int dst, step;
            switch (rotation) {
                case 90:  dst = h - 1 - row; step = h; break;
                case 180: dst = (h - row) * w - 1; step = -1; break;
                case 270: dst = (w - 1) * h + row; step = -h; break;
                default:  dst = row * w; step = 1;
            }
            int src = start + row * rowStride;
            for (int col = 0; col < w; col++, src += pixelStride, dst += step) {
                int gray = data.get(src) & 255;
                out.pixels[dst] = 0xff000000 | (gray * 0x010101);
            }
        }
        return out;
    }
}
