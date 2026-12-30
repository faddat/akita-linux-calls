// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.util.Arrays;

/** Main thread only. One instance per authenticated LAN chat. */
final class VoiceState {
    enum Stage {
        WAIT, READY, ASK_CALL, REQUESTED, CANCELLING, DIALING, RINGING, ASK_ANSWER,
        ACCEPTING, ACTIVE, ENDING, OFF
    }
    enum Command { NONE, CALL, ACCEPT, END, MUTE, UNMUTE }

    // Android may return a permission response to a replacement Activity.
    // Never recycle the request code in this process.
    private static int nextRequest = 0x4000;
    private final String peer;
    private int request, lastInbound, lastOutbound;
    private boolean requestedMute;
    Stage stage = Stage.WAIT;
    String session;
    int call;
    boolean muted, mutePending;

    VoiceState(String peer) { this.peer = peer; }

    static Object[] startFields(Model.Profile profile, String path, String bind) {
        Object[] fields = profile.startFields(path, bind);
        if (profile != Model.Profile.LAN) return fields;
        Object[] enabled = Arrays.copyOf(fields, fields.length + 2);
        enabled[fields.length] = "voice";
        enabled[fields.length + 1] = true;
        return enabled;
    }

    boolean waitingPermission(int code) {
        return code != 0 && request == code && (stage == Stage.ASK_CALL || stage == Stage.ASK_ANSWER);
    }

    int ask(boolean answer) {
        if (stage != (answer ? Stage.RINGING : Stage.READY) || nextRequest > 0xffff) return 0;
        stage = answer ? Stage.ASK_ANSWER : Stage.ASK_CALL;
        return request = nextRequest++;
    }

    Command permission(int code, boolean granted) {
        if (!waitingPermission(code)) return Command.NONE;
        request = 0;
        if (!granted) return end();
        boolean answer = stage == Stage.ASK_ANSWER;
        stage = answer ? Stage.ACCEPTING : Stage.REQUESTED;
        return answer ? Command.ACCEPT : Command.CALL;
    }

    Command toggle() {
        if (stage != Stage.ACTIVE || mutePending) return Command.NONE;
        requestedMute = !muted;
        // Both directions of this transition prohibit submission until ACK.
        muted = mutePending = true;
        return requestedMute ? Command.MUTE : Command.UNMUTE;
    }

    Command end() {
        request = 0;
        if (stage == Stage.ASK_CALL) {
            stage = Stage.READY;
            return Command.NONE;
        }
        // Remember the cancellation until the core supplies the ID to end.
        if (stage == Stage.REQUESTED) {
            stage = Stage.CANCELLING;
            return Command.NONE;
        }
        if (call == 0 || stage == Stage.ENDING) return Command.NONE;
        stage = Stage.ENDING;
        mutePending = false;
        return Command.END;
    }

    Command afterControl() {
        return stage == Stage.CANCELLING && call > 0 ? end() : Command.NONE;
    }

    int timeoutMillis() {
        switch (stage) {
            case ACTIVE: return mutePending ? 4000 : 0;
            case REQUESTED: case CANCELLING: case ACCEPTING: case ENDING: return 4000;
            case ASK_CALL: case ASK_ANSWER: case DIALING: case RINGING: return 25000;
            default: return -1;
        }
    }

    boolean playing(String token, int id) {
        return stage == Stage.ACTIVE && id == call && session.equals(token);
    }

    private void reset(Stage next) {
        stage = next;
        request = call = 0;
        muted = mutePending = false;
    }

    boolean control(String remote, String token, String state, int id, boolean mute) {
        if (stage == Stage.OFF || !peer.equals(remote)) return false;
        if (session == null) {
            if (!state.equals("ready") && !state.equals("unavailable")) return false;
            if (!token.matches("[a-f0-9]{16}")) throw new IllegalStateException();
            session = token;
        } else if (!session.equals(token)) return false;

        if (id < 0 || (id == 0) != (state.equals("ready") || state.equals("unavailable")))
            throw new IllegalStateException();
        switch (state) {
            case "unavailable":
                reset(Stage.OFF);
                break;
            case "ready":
                if (stage != Stage.WAIT) return false;
                reset(Stage.READY);
                break;
            case "ringing":
                if (id <= lastInbound || (stage != Stage.READY && stage != Stage.ASK_CALL
                        && stage != Stage.REQUESTED && stage != Stage.CANCELLING)) return false;
                // A ring in the native queue can win a race with Call. Consent
                // for an outgoing call is never consent to answer this one.
                if (stage != Stage.CANCELLING) reset(Stage.RINGING);
                call = lastInbound = id;
                break;
            case "dialing":
                if ((stage != Stage.REQUESTED && stage != Stage.CANCELLING) || id <= lastOutbound)
                    return false;
                if (stage != Stage.CANCELLING) stage = Stage.DIALING;
                call = lastOutbound = id;
                break;
            case "active":
                if (id != call) return false;
                if (stage == Stage.ACTIVE) {
                    if (!mutePending || requestedMute != mute) return false;
                } else if (stage != Stage.DIALING && stage != Stage.ACCEPTING) return false;
                stage = Stage.ACTIVE;
                muted = mute;
                mutePending = false;
                break;
            case "ended":
                if (id != call) return false;
                reset(Stage.WAIT);
                break;
            default: throw new IllegalStateException();
        }
        return true;
    }
}
