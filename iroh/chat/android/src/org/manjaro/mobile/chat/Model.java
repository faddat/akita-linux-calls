// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.ArrayDeque;
import java.util.List;
import java.util.Set;

/** Main-thread state only. A peer ID must remain pinned for the whole session. */
final class Model {
    enum Profile {
        LAN("mm-chat", "LAN", "lan", "mm1."),
        RELAY("mm-chat-relay", "Relay", "relay", "mmr1."),
        PEER("mm-chat-relay", "Peer", "peer", "mmp1.");

        final String directory, label, wire, prefix;
        Profile(String directory, String label, String wire, String prefix) {
            this.directory = directory;
            this.label = label;
            this.wire = wire;
            this.prefix = prefix;
        }

        boolean internet() { return this == RELAY || this == PEER; }

        Object[] startFields(String directoryPath, String bind) {
            if (internet()) {
                check(bind == null);
                return new Object[]{"dir", directoryPath, "profile", wire};
            }
            check(ipv4(bind));
            return new Object[]{"dir", directoryPath, "bind", bind, "port", 0};
        }
    }

    enum Phase {
        OFF, STARTING, READY, DIALING, REQUEST, ACCEPTING, VERIFY, CHAT, ENDING
    }

    static final int HISTORY = 100;
    static final class Message {
        final String text;
        final int tag;
        final boolean mine;
        boolean delivered;
        Message(String text, int tag, boolean mine) {
            this.text = text;
            this.tag = tag;
            this.mine = mine;
        }
    }

    Phase phase = Phase.OFF;
    Profile profile = Profile.LAN;
    String relayHost = "";
    String route = "";
    String local = "", address = "", invite = "", peer = "";
    final List<Message> messages = new ArrayList<>();
    boolean trimmed;
    private boolean relayVoice;
    private Phase previous;
    private long nextTag = 1;
    private final ArrayDeque<Integer> pending = new ArrayDeque<>();

    // Only a first scan (null) can choose a default. A lost address leaves the
    // selection empty until the user explicitly chooses an available link.
    static String addressAfterScan(String previous, Set<String> available) {
        if (previous == null) return available.isEmpty() ? null : available.iterator().next();
        return available.contains(previous) ? previous : "";
    }

    boolean canStart(String selected, Set<String> available) {
        return phase == Phase.OFF && (profile.internet()
                || (selected != null && !selected.isEmpty() && available.contains(selected)));
    }

    static boolean ipv4(String ip) {
        if (ip == null) return false;
        if (ip.equals("127.0.0.1")) return true;
        String[] fields = ip.split("\\.", -1);
        if (fields.length != 4) return false;
        int[] n = new int[4];
        for (int i = 0; i < 4; ++i) {
            if (!fields[i].matches("0|[1-9][0-9]{0,2}")) return false;
            n[i] = Integer.parseInt(fields[i]);
            if (n[i] > 255) return false;
        }
        return n[0] == 10 || (n[0] == 172 && n[1] >= 16 && n[1] <= 31)
                || (n[0] == 192 && n[1] == 168) || (n[0] == 169 && n[1] == 254 && n[2] > 0 && n[2] < 255);
    }

    static String invite(String input) {
        if (input == null) return null;
        String result = input.replaceAll("^\\s+|\\s+$", "");
        return result.matches("[!-~]{1,256}") ? result : null;
    }

    String ticket(String raw) {
        String value = invite(raw);
        if (value == null) return null;
        if (profile.internet())
            return value.startsWith(profile.prefix)
                    && value.substring(profile.prefix.length()).matches("[A-Za-z0-9_-]{1,251}") ? value : null;
        return value.startsWith(Profile.RELAY.prefix) || value.startsWith(Profile.PEER.prefix) ? null : value;
    }

    boolean shouldStop(String code) {
        return phase == Phase.STARTING || code.equals("relay_unavailable") || code.equals("relay_lost");
    }

    static String text(String input) {
        if (input == null || input.length() > 8192) return null;
        String s = input.replace("\r\n", "\n");
        boolean visible = false;
        for (int i = 0; i < s.length();) {
            int c = s.codePointAt(i);
            if ((c >= 0xd800 && c <= 0xdfff)
                    || (Character.isISOControl(c) && c != '\n' && c != '\t')) return null;
            visible |= !Character.isWhitespace(c) && !Character.isSpaceChar(c);
            i += Character.charCount(c);
        }
        return visible && s.getBytes(StandardCharsets.UTF_8).length <= 4096 ? s : null;
    }

    private static void check(boolean ok) {
        if (!ok) throw new IllegalStateException();
    }

    private static boolean id(String value) {
        return value != null && value.matches("[0-9a-f]{64}");
    }

    void select(Profile choice) {
        check(phase == Phase.OFF && choice != null);
        relayVoice = false;
        profile = choice;
    }

    // These are independent choices for one Internet sharing session.
    void tryDirect(boolean allow) {
        check(phase == Phase.OFF && profile.internet());
        profile = allow ? Profile.PEER : Profile.RELAY;
    }

    void allowRelayVoice(boolean allow) {
        check(phase == Phase.OFF && profile.internet());
        relayVoice = allow;
    }

    boolean relayVoice() {
        return profile.internet() && relayVoice;
    }

    void start(String bind) {
        check(phase == Phase.OFF && (profile.internet() ? bind == null : ipv4(bind)));
        phase = Phase.STARTING;
        address = bind == null ? "" : bind;
    }

    void readyRelay(String own, String hostname, String value) {
        check(phase == Phase.STARTING && profile.internet() && id(own)
                && value != null && value.equals(ticket(value)));
        check(hostname != null && !hostname.isEmpty() && hostname.length() <= 254);
        String host = hostname.endsWith(".") ? hostname.substring(0, hostname.length() - 1) : hostname;
        for (String label : host.split("[.]", -1))
            check(label.matches("[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"));
        local = own;
        relayHost = hostname;
        invite = value;
        phase = Phase.READY;
    }

    void ready(String own, String bound, String value) {
        check(phase == Phase.STARTING && profile == Profile.LAN && id(own) && value != null
                && value.equals(ticket(value)) && bound != null && bound.startsWith(address + ":"));
        String port = bound.substring(address.length() + 1);
        check(port.matches("[1-9][0-9]{0,4}") && Integer.parseInt(port) <= 65535);
        local = own;
        address = bound;
        invite = value;
        phase = Phase.READY;
    }

    void dial() {
        check(phase == Phase.READY);
        phase = Phase.DIALING;
    }

    void pin(String remote, boolean incoming) {
        check(id(remote) && !remote.equals(local));
        if (incoming) {
            // An inbound connection can win the race with our queued connect.
            check(phase == Phase.READY || (phase == Phase.DIALING && peer.isEmpty()));
            phase = Phase.REQUEST;
        } else {
            check(phase == Phase.DIALING || phase == Phase.ENDING);
        }
        check(peer.isEmpty() || peer.equals(remote));
        peer = remote;
    }

    void accept() {
        check(phase == Phase.REQUEST);
        phase = Phase.ACCEPTING;
    }

    void connected(String remote) {
        check(id(remote) && remote.equals(peer));
        if (phase == Phase.ENDING) return;
        check(phase == Phase.ACCEPTING || phase == Phase.DIALING);
        // The caller sees a final comparison screen even if acceptance was fast.
        phase = phase == Phase.ACCEPTING ? Phase.CHAT : Phase.VERIFY;
        if (profile == Profile.PEER) route = "checking";
    }

    boolean path(String remote, String value) {
        if (profile != Profile.PEER || (phase != Phase.CHAT && phase != Phase.VERIFY)
                || !peer.equals(remote)) return false;
        // A missing or unfamiliar route can never justify a direct-path claim.
        route = "direct".equals(value) || "relay".equals(value) ? value : "checking";
        return true;
    }

    void verified() {
        check(phase == Phase.VERIFY);
        phase = Phase.CHAT;
    }

    void ending() {
        check(phase == Phase.DIALING || phase == Phase.REQUEST || phase == Phase.ACCEPTING
                || phase == Phase.VERIFY || phase == Phase.CHAT);
        previous = phase;
        phase = Phase.ENDING;
    }

    void rejected() {
        if (phase == Phase.DIALING && peer.isEmpty()) phase = Phase.READY;
        else if (phase == Phase.ACCEPTING) phase = Phase.REQUEST;
        else if (phase == Phase.ENDING) phase = previous;
    }

    void disconnected() {
        check(phase != Phase.OFF && phase != Phase.STARTING);
        messages.clear();
        pending.clear();
        peer = "";
        route = "";
        trimmed = false;
        phase = Phase.READY;
    }

    private void add(Message message) {
        if (messages.size() >= HISTORY) {
            messages.remove(0);
            trimmed = true;
        }
        messages.add(message);
    }

    boolean canSend() {
        return phase == Phase.CHAT && pending.size() < 32 && nextTag <= Integer.MAX_VALUE;
    }

    int send(String value) {
        check(canSend() && value != null && value.equals(text(value)));
        int tag = (int)nextTag++;
        pending.add(tag);
        add(new Message(value, tag, true));
        return tag;
    }

    boolean incoming(String remote, String value, int tag) {
        check(remote.equals(peer) && tag > 0 && value != null && value.equals(text(value)));
        if (phase == Phase.ENDING) return false;
        check(phase == Phase.CHAT || phase == Phase.VERIFY);
        add(new Message(value, tag, false));
        return phase == Phase.CHAT;
    }

    void delivered(int tag) {
        check(tag > 0);
        if (!pending.remove((Integer)tag)) return;
        for (Message message : messages) {
            if (message.mine && message.tag == tag) {
                message.delivered = true;
                return;
            }
        }
        // The message may already have left the bounded window.
    }
}
