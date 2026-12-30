// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.io.IOException;
import java.nio.file.DirectoryStream;
import java.nio.file.Files;
import java.nio.file.Path;
import static java.nio.file.LinkOption.NOFOLLOW_LINKS;

/** Test-only guard for a fresh Google APIs Android 35 ARM64 virtual device. */
final class UiGuard {
    static boolean allowed(String optIn, boolean debug, int sdk, String hardware, String product,
                           String device, String fingerprint, String abi) {
        return "fresh-arm64-avd".equals(optIn) && debug && sdk == 35
                && "ranchu".equals(hardware) && "sdk_gphone64_arm64".equals(product)
                && "emu64a".equals(device) && "arm64-v8a".equals(abi)
                && fingerprint != null && fingerprint.startsWith("google/sdk_gphone64_arm64/emu64a:15/");
    }

    // Inspect directory metadata only. Never open, create, read or remove a user file.
    static boolean clean(Path root, boolean optional, boolean after) throws IOException {
        if (optional && Files.notExists(root, NOFOLLOW_LINKS)) return true;
        if (!Files.isDirectory(root, NOFOLLOW_LINKS)) return false;
        try (DirectoryStream<Path> children = Files.newDirectoryStream(root)) {
            for (Path entry : children) {
                if (!Files.isDirectory(entry, NOFOLLOW_LINKS)) return false;
                String name = entry.getFileName().toString();
                boolean cache = name.equals("cache") || name.equals("code_cache");
                if (!cache && !name.equals("files") && !name.equals("no_backup")) return false;
                if (after && cache) continue; // The Android renderer can populate its caches.
                try (DirectoryStream<Path> items = Files.newDirectoryStream(entry)) {
                    if (items.iterator().hasNext()) return false;
                }
            }
        }
        return true;
    }

    private UiGuard() {}
}
