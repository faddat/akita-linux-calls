// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

/** One foreground run, one permission decision and one stable, mode-matched result. */
final class ScanGate {
    static final long TIMEOUT = 90000;
    private enum Phase { NEW, ASKING, READY, LIVE, DONE }
    private static int next = 0x3100;
    private final long expires;
    final Model.Profile mode;
    private int request;
    private Phase phase = Phase.NEW;
    private String last;
    private long lastTime;

    ScanGate(Model.Profile mode, long now) {
        this.mode = mode;
        expires = now + TIMEOUT;
    }

    boolean expired(long now) { return now >= expires; }
    boolean asking() { return phase == Phase.ASKING; }
    boolean live() { return phase == Phase.LIVE; }
    boolean done() { return phase == Phase.DONE; }

    int begin(boolean granted) {
        if (phase != Phase.NEW) return 0;
        if (granted) phase = Phase.READY;
        else if (next < 0x5100) {
            request = next++;
            phase = Phase.ASKING;
        } else close();
        return request;
    }

    boolean permission(int code, boolean granted, long now) {
        if (!asking() || request != code) return false;
        phase = granted && !expired(now) ? Phase.READY : Phase.DONE;
        return true;
    }

    boolean start(long now) {
        if (phase != Phase.READY || expired(now)) return false;
        phase = Phase.LIVE;
        return true;
    }

    String offer(String candidate, long now) {
        if (!live() || expired(now)) return null;
        if (!QrCodec.valid(candidate, mode)) {
            last = null;
            return null;
        }
        if (candidate.equals(last) && now > lastTime && now - lastTime < 1200) {
            close();
            return candidate;
        }
        last = candidate;
        lastTime = now;
        return null;
    }

    void close() {
        last = null;
        phase = Phase.DONE;
    }
}
