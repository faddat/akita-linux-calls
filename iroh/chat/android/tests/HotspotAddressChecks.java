// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;

/** Host-only synthetic maps. Never enumerate an interface or start a hotspot. */
public final class HotspotAddressChecks {
    private static int count;
    private static final String STATION = "192.168.44.8";
    private static final String HOST = "172.22.73.19";
    private static final String OTHER = "10.5.4.250";
    private static final Map<String, String> EMPTY = Collections.emptyMap();
    private static final Map<String, String> BEFORE = map(STATION, "wlan0");
    private static final Map<String, String> CURRENT = map(STATION, "wlan0", HOST, "wlan1");

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError("Check " + count);
        ++count;
    }

    private static Map<String, String> map(String... pairs) {
        Map<String, String> result = new LinkedHashMap<>();
        for (int i = 0; i < pairs.length; i += 2) result.put(pairs[i], pairs[i+1]);
        return Collections.unmodifiableMap(result);
    }

    private static void names() {
        for (String name : new String[]{"wlan0", "wlan1", "ap0", "swlan0", "wifi2", "ap_br_wlan2", "ap12"}) {
            check(HotspotAddress.eligible(name));
            check(HOST.equals(HotspotAddress.candidate(EMPTY, map(HOST, name))));
        }
        for (String name : new String[]{null, "", "wlan", "wlan-1", "wlan01", "wlan0:1", " ap0",
                "ap0 ", "wlan0\n", "ap_br_", "ap_br_wlan", "ap_br_eth0", "ap_br_wlan012345",
                "WLAN0", "wlan១", "wifi0-vpn", "tun0", "vpn0", "wg0", "ppp0", "dummy0", "lo",
                "rmnet_data0", "rmnet0", "ccmni0", "clat4", "p2p0", "p2p-wlan0-0", "eth0",
                "usb0", "rndis0", "ncm0", "en0", "bnep0", "ap12345678901234"}) {
            check(!HotspotAddress.eligible(name));
            check(HotspotAddress.candidate(EMPTY, map(HOST, name)) == null);
            check(!HotspotAddress.retained(EMPTY, map(HOST, name), HOST, name));
        }
    }

    private static void addresses() {
        for (String ip : new String[]{"10.0.0.1", "10.255.6.12", "172.16.1.1", "172.31.255.254",
                "192.168.7.4", "192.168.231.201"}) {
            Map<String, String> visible = map(ip, "ap0");
            check(ip.equals(HotspotAddress.candidate(BEFORE, visible)));
            check(HotspotAddress.retained(BEFORE, visible, ip, "ap0"));
        }
        for (String ip : new String[]{null, "", "127.0.0.1", "127.0.0.2", "169.254.1.2",
                "169.254.254.254", "0.0.0.0", "255.255.255.255", "172.15.0.1", "172.32.0.1",
                "192.169.0.1", "192.0.2.41", "100.64.0.1", "8.8.8.8", "224.1.1.1", "localhost",
                "::1", "fe80::1%wlan0", "::ffff:192.168.1.1", "10.2.3", "10.2.3.4:88", "10.2.3.4 ",
                "10.2.3.999", "10.0.0.01", "10.1.1.-1", "192.168.1.5/24"}) {
            Map<String, String> visible = map(ip, "ap0");
            check(HotspotAddress.candidate(EMPTY, visible) == null);
            check(!HotspotAddress.retained(EMPTY, visible, ip, "ap0"));
        }
    }

    private static void changes() {
        check(HotspotAddress.candidate(null, CURRENT) == null);
        check(HotspotAddress.candidate(BEFORE, null) == null);
        check(HotspotAddress.candidate(BEFORE, EMPTY) == null);
        check(HotspotAddress.candidate(BEFORE, BEFORE) == null);
        check(HOST.equals(HotspotAddress.candidate(BEFORE, CURRENT)));
        check(HOST.equals(HotspotAddress.candidate(BEFORE, map(HOST, "wlan1", STATION, "wlan0"))));
        check(HOST.equals(HotspotAddress.candidate(BEFORE, map(HOST, "ap0", OTHER, "rmnet0"))));
        check(HotspotAddress.candidate(BEFORE, map(STATION, "ap0")) == null);
        check(HotspotAddress.candidate(BEFORE, map(STATION, "ap0", HOST, "wlan1")) == null);
        check(HotspotAddress.candidate(map(HOST, "eth0"), CURRENT) == null);
        check(HotspotAddress.candidate(BEFORE, map(HOST, "wlan0")) == null);
        check(HotspotAddress.candidate(BEFORE, map(STATION, "wlan0", HOST, "wlan0")) == null);
        check(HotspotAddress.candidate(BEFORE, map(HOST, "wlan1", OTHER, "ap0")) == null);
        check(HotspotAddress.candidate(BEFORE, map(HOST, "wlan1", OTHER, "wlan1")) == null);
        check(HotspotAddress.candidate(BEFORE, map(OTHER, "wlan0", HOST, "wlan1")) == null);
    }

    private static void retention() {
        check(HotspotAddress.retained(BEFORE, CURRENT, HOST, "wlan1"));
        check(HotspotAddress.retained(BEFORE, map(HOST, "wlan1"), HOST, "wlan1"));
        check(!HotspotAddress.retained(BEFORE, CURRENT, STATION, "wlan0"));
        check(!HotspotAddress.retained(BEFORE, CURRENT, HOST, "ap0"));
        check(!HotspotAddress.retained(BEFORE, CURRENT, null, "wlan1"));
        check(!HotspotAddress.retained(BEFORE, CURRENT, HOST, null));
        check(!HotspotAddress.retained(BEFORE, null, HOST, "wlan1"));
        check(!HotspotAddress.retained(null, CURRENT, HOST, "wlan1"));
        check(!HotspotAddress.retained(BEFORE, BEFORE, HOST, "wlan1"));
        check(!HotspotAddress.retained(BEFORE, map(OTHER, "wlan1"), HOST, "wlan1"));
        check(!HotspotAddress.retained(BEFORE, map(HOST, "wlan2"), HOST, "wlan1"));
        check(!HotspotAddress.retained(BEFORE, map(HOST, "wlan1", OTHER, "ap0"), HOST, "wlan1"));
        check(!HotspotAddress.retained(BEFORE, map(HOST, "wlan1", OTHER, "wlan1"), HOST, "wlan1"));
    }

    public static void main(String[] args) {
        names();
        addresses();
        changes();
        retention();
        System.out.println("PASS " + count + " synthetic hotspot address checks");
    }
}
