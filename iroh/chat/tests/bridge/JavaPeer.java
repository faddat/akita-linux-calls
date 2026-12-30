// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.OutputStream;
import static java.nio.charset.StandardCharsets.UTF_8;

/** Private one-request/one-response pipe to the Swift fixture, on a desktop JVM. */
public final class JavaPeer {
    public static void main(String[] args) throws Exception {
        if (System.console() != null || args.length != 0) throw new IllegalStateException();
        BufferedReader input = new BufferedReader(new InputStreamReader(System.in, UTF_8));
        OutputStream output = System.out;
        try {
            for (;;) {
                String line = input.readLine();
                if (line == null) return;
                byte[] reply = "ok".getBytes(UTF_8);
                if (line.equals("poll")) {
                    byte[] event = Bridge.poll();
                    reply = event == null ? "empty".getBytes(UTF_8) : event;
                } else if (line.startsWith("start ")) {
                    if (Bridge.start(line.substring(6).getBytes(UTF_8)) != 0) throw new AssertionError();
                } else if (line.startsWith("command ")) {
                    if (Bridge.command(line.substring(8).getBytes(UTF_8)) != 0) throw new AssertionError();
                } else if (line.equals("bounds")) {
                    // A JNI C string must reject NUL bytes before reaching the core.
                    if (Bridge.command(null) == 0 || Bridge.command(new byte[0]) == 0 ||
                        Bridge.command("x\0y".getBytes(UTF_8)) == 0 ||
                        Bridge.command("x".repeat(32769).getBytes(UTF_8)) == 0) throw new AssertionError();
                } else if (line.equals("stop")) {
                    Bridge.stop();
                    if (Bridge.poll() != null) throw new AssertionError();
                } else {
                    throw new AssertionError();
                }
                output.write(reply);
                output.write('\n');
                output.flush();
                if (line.equals("stop")) return;
            }
        } finally {
            Bridge.stop();
        }
    }
}
