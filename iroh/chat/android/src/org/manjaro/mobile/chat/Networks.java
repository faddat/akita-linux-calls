// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.SocketException;
import java.util.Enumeration;
import java.util.LinkedHashMap;
import java.util.Map;

/** Read the current list of local IPs without scanning for hosts or Wi-Fi SSIDs. */
final class Networks {
    static final String LOCAL = "127.0.0.1";

    private static void add(Map<String, String> choices, InetAddress addr, String kind) {
        if (addr instanceof Inet4Address && !addr.isLoopbackAddress()
                && Model.ipv4(addr.getHostAddress())) choices.putIfAbsent(addr.getHostAddress(), kind);
    }

    @SuppressWarnings("deprecation")
    static Map<String, String> current(Context context) {
        Map<String, String> choices = new LinkedHashMap<>();
        try {
            ConnectivityManager mgr = context.getSystemService(ConnectivityManager.class);
            for (Network n : mgr.getAllNetworks()) {
                NetworkCapabilities caps = mgr.getNetworkCapabilities(n);
                LinkProperties links = mgr.getLinkProperties(n);
                if (caps == null || links == null || caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
                        || caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) continue;
                String kind;
                if (caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) kind = "Wi-Fi";
                else if (caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)) kind = "Ethernet";
                else if (caps.hasTransport(NetworkCapabilities.TRANSPORT_USB)) kind = "USB";
                else continue;
                for (LinkAddress link : links.getLinkAddresses()) add(choices, link.getAddress(), kind);
            }
        } catch (RuntimeException ignored) {
            // Some builds expose isolated links only through NetworkInterface.
        }
        try {
            Enumeration<NetworkInterface> adapters = NetworkInterface.getNetworkInterfaces();
            while (adapters != null && adapters.hasMoreElements()) {
                NetworkInterface ni = adapters.nextElement();
                String name = ni.getName();
                String kind;
                if (name.matches("(wlan|wifi|ap)[0-9]+") || HotspotFeature.eligible(name)) kind = "Wi-Fi";
                else if (name.matches("(usb|rndis|ncm)[0-9]+")) kind = "USB";
                else if (name.matches("eth[0-9]+")) kind = "Ethernet";
                else continue;
                if (!ni.isUp() || ni.isLoopback()) continue;
                Enumeration<InetAddress> ips = ni.getInetAddresses();
                while (ips.hasMoreElements()) add(choices, ips.nextElement(), kind);
            }
        } catch (RuntimeException | SocketException ignored) { }
        choices.put(LOCAL, "Loopback test");
        return choices;
    }

    private Networks() {}
}
