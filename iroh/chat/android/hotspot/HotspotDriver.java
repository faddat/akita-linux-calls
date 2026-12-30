// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.Manifest;
import android.content.Context;
import android.content.pm.PackageManager;
import android.net.wifi.SoftApConfiguration;
import android.net.wifi.WifiManager;
import android.net.wifi.WifiManager.LocalOnlyHotspotReservation;
import android.net.wifi.WifiSsid;
import android.os.Handler;
import android.os.Looper;
import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.StandardCharsets;

/** Android 13+ local-only hotspot. Android chooses all network settings. */
class HotspotDriver {
    interface Lease {
        String name();
        String password();
        String security();
        void close();
    }

    interface Listener {
        void started(Lease lease);
        void stopped();
        void failed(String message);
    }

    private static final String PERMISSION = "Allow Nearby devices to start a local hotspot.";
    private static final String UNAVAILABLE = "Local hotspot unavailable. Try again later.";
    private static final String UNSUPPORTED = "This hotspot configuration is unsupported.";

    private static boolean permitted(Context app) {
        return app.checkSelfPermission(Manifest.permission.NEARBY_WIFI_DEVICES)
                == PackageManager.PERMISSION_GRANTED;
    }

    void request(Context context, Listener target) {
        try {
            Context app = context.getApplicationContext();
            if (!permitted(app)) {
                target.failed(PERMISSION);
                return;
            }
            WifiManager wifi = app.getSystemService(WifiManager.class);
            if (wifi == null) {
                target.failed(UNAVAILABLE);
                return;
            }
            wifi.startLocalOnlyHotspot(new Callback(app, target), new Handler(Looper.getMainLooper()));
        } catch (SecurityException denied) {
            target.failed(PERMISSION);
        } catch (RuntimeException unavailable) {
            target.failed(UNAVAILABLE);
        }
    }

    static String security(int type) {
        switch (type) {
            case SoftApConfiguration.SECURITY_TYPE_WPA2_PSK: return "WPA2";
            case SoftApConfiguration.SECURITY_TYPE_WPA3_SAE_TRANSITION: return "WPA2/WPA3";
            case SoftApConfiguration.SECURITY_TYPE_WPA3_SAE: return "WPA3";
            default: return null;
        }
    }

    static String decodeName(byte[] raw) {
        if (raw == null || raw.length == 0 || raw.length > 32) return null;
        try {
            // Do not substitute replacement characters or display a hex fallback.
            return StandardCharsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(raw)).toString();
        } catch (CharacterCodingException invalid) {
            return null;
        }
    }

    static boolean valid(String name, String password, String security) {
        if (!"WPA2".equals(security) && !"WPA2/WPA3".equals(security) && !"WPA3".equals(security))
            return false;
        if (name == null || name.isEmpty() || name.length() > 32 || name.startsWith(" ")
                || name.endsWith(" ") || "<unknown ssid>".equalsIgnoreCase(name)) return false;
        int bytes = 0;
        for (int i = 0; i < name.length();) {
            int cp = name.codePointAt(i);
            int type = Character.getType(cp);
            // A combining mark needs a visible base. Preserve ordinary accents and Khmer.
            if (i == 0 && (type == Character.NON_SPACING_MARK || type == Character.ENCLOSING_MARK
                    || type == Character.COMBINING_SPACING_MARK)) return false;
            if (type == Character.CONTROL || type == Character.FORMAT || type == Character.SURROGATE
                    || type == Character.PRIVATE_USE || type == Character.UNASSIGNED
                    || (cp != ' ' && Character.isSpaceChar(cp)) || cp == 0xfffd || cp == 0xfffc
                    || cp == 0x115f || cp == 0x1160 || cp == 0x2800 || cp == 0x3164 || cp == 0xffa0
                    || cp == 0x034f || (cp >= 0xfe00 && cp <= 0xfe0f)
                    || (cp >= 0xe0100 && cp <= 0xe01ef)) return false;
            bytes += cp < 0x80 ? 1 : cp < 0x800 ? 2 : cp < 0x10000 ? 3 : 4;
            i += Character.charCount(cp);
        }
        if (bytes > 32 || password == null || password.length() < 8 || password.length() > 63
                || password.startsWith(" ") || password.endsWith(" ")) return false;
        for (int i = 0; i < password.length(); ++i) {
            char c = password.charAt(i);
            if (c < 0x20 || c > 0x7e) return false;
        }
        return true;
    }

    private static void release(LocalOnlyHotspotReservation reservation) {
        if (reservation == null) return;
        try { reservation.close(); }
        catch (RuntimeException ignored) { /* The system may already have stopped it. */ }
    }

    private static final class Active implements Lease {
        private LocalOnlyHotspotReservation reservation;
        private String name, password, security;

        Active(LocalOnlyHotspotReservation reservation, String name, String password, String security) {
            this.reservation = reservation;
            this.name = name;
            this.password = password;
            this.security = security;
        }

        @Override public synchronized String name() { return name; }
        @Override public synchronized String password() { return password; }
        @Override public synchronized String security() { return security; }
        synchronized boolean owns(LocalOnlyHotspotReservation value) { return reservation == value; }

        @Override public void close() {
            LocalOnlyHotspotReservation current;
            synchronized (this) {
                current = reservation;
                reservation = null;
                name = password = security = null;
            }
            release(current);
        }
    }

    private static final class Callback extends WifiManager.LocalOnlyHotspotCallback {
        private final Context app;
        private final Listener target;
        private Active active;
        private boolean done;

        Callback(Context app, Listener target) {
            this.app = app;
            this.target = target;
        }

        @Override public void onStarted(LocalOnlyHotspotReservation reservation) {
            if (done || active != null) {
                if (active == null || !active.owns(reservation)) release(reservation);
                return;
            }
            String failure = UNSUPPORTED;
            try {
                if (!permitted(app)) {
                    failure = PERMISSION;
                } else if (reservation != null) {
                    SoftApConfiguration config = reservation.getSoftApConfiguration();
                    WifiSsid ssid = config == null ? null : config.getWifiSsid();
                    if (ssid != null) {
                        String name = decodeName(ssid.getBytes());
                        String security = security(config.getSecurityType());
                        String password = config.getPassphrase();
                        if (valid(name, password, security))
                            active = new Active(reservation, name, password, security);
                    }
                }
            } catch (SecurityException denied) {
                failure = PERMISSION;
            } catch (RuntimeException unavailable) {
                failure = UNAVAILABLE;
            }
            if (active == null) {
                done = true;
                release(reservation);
                target.failed(failure);
                return;
            }
            try {
                target.started(active);
            } catch (RuntimeException unavailable) {
                finish(UNAVAILABLE);
            }
        }

        @Override public void onStopped() { finish(null); }

        @Override public void onFailed(int reason) {
            switch (reason) {
                case ERROR_NO_CHANNEL: finish("No Wi-Fi channel is available. Try again later."); break;
                case ERROR_INCOMPATIBLE_MODE: finish("Another Wi-Fi mode is in use."); break;
                case ERROR_TETHERING_DISALLOWED: finish("Hotspots are restricted on this device."); break;
                default: finish(UNAVAILABLE);
            }
        }

        private void finish(String message) {
            if (done) return;
            done = true;
            if (active != null) active.close();
            if (message == null) target.stopped();
            else target.failed(message);
        }
    }
}
