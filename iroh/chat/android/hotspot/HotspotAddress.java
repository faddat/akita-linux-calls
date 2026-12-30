// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.SocketException;
import java.util.Collections;
import java.util.Enumeration;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;

/**
 * Address evidence for one local-only hotspot reservation. A name and an address
 * cannot prove AP ownership or distinguish a radio replaced between snapshots.
 * Require user confirmation and keep the original baseline for the whole session.
 */
final class HotspotAddress {
    private HotspotAddress() {}

    static boolean eligible(String name) {
        return name != null && name.length() <= 15
                && name.matches("(wlan|swlan|wifi|ap|ap_br_wlan)(0|[1-9][0-9]*)");
    }

    private static boolean privateV4(String address) {
        // Model also accepts loopback and link-local addresses for other modes.
        return Model.ipv4(address) && !address.startsWith("127.") && !address.startsWith("169.254.");
    }

    static Map<String, String> snapshot() throws SocketException {
        Map<String, String> addresses = new LinkedHashMap<>();
        Set<String> occupied = new HashSet<>();
        Enumeration<NetworkInterface> interfaces = NetworkInterface.getNetworkInterfaces();
        if (interfaces == null) throw new SocketException("No interface snapshot");
        while (interfaces.hasMoreElements()) {
            NetworkInterface adapter = interfaces.nextElement();
            if (!adapter.isUp() || adapter.isLoopback()) continue;
            String name = adapter.getName();
            boolean wireless = eligible(name) && !adapter.isPointToPoint();
            Enumeration<InetAddress> ips = adapter.getInetAddresses();
            while (ips.hasMoreElements()) {
                InetAddress ip = ips.nextElement();
                if (!(ip instanceof Inet4Address)) continue;
                String address = ip.getHostAddress();
                if (!privateV4(address)) continue;
                // A VPN or another link can also own the same private address.
                // Do not silently overwrite either assignment in an IP-keyed map.
                if (addresses.containsKey(address) || (wireless && occupied.contains(address)))
                    throw new SocketException("Ambiguous Wi-Fi address");
                if (wireless) addresses.put(address, name);
                else occupied.add(address);
            }
        }
        return Collections.unmodifiableMap(addresses);
    }

    static String candidate(Map<String, String> before, Map<String, String> current) {
        if (before == null || current == null) return null;
        String found = null;
        for (Map.Entry<String, String> entry : current.entrySet()) {
            String address = entry.getKey(), adapter = entry.getValue();
            if (!eligible(adapter) || !privateV4(address)) continue;
            if (before.containsKey(address)) {
                if (!adapter.equals(before.get(address))) return null;
                continue;
            }
            // Reject a DHCP change on an existing station as well as multiple
            // new addresses, even when they all belong to one adapter.
            if (before.containsValue(adapter) || found != null) return null;
            found = address;
        }
        return found;
    }

    static boolean retained(Map<String, String> before, Map<String, String> current,
                            String address, String adapter) {
        return address != null && adapter != null && address.equals(candidate(before, current))
                && adapter.equals(current.get(address));
    }
}
