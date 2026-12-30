// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;

/** Host-only fixtures under the build's disposable workspace. */
public final class UiGuardChecks {
    private static int count;

    private static void check(boolean ok) {
        if (!ok) throw new AssertionError();
        ++count;
    }

    public static void main(String[] args) throws Exception {
        String yes = "fresh-arm64-avd", hw = "ranchu", product = "sdk_gphone64_arm64";
        String device = "emu64a", fingerprint = "google/sdk_gphone64_arm64/emu64a:15/test";
        String abi = "arm64-v8a";
        check(UiGuard.allowed(yes, true, 35, hw, product, device, fingerprint, abi));
        for (String bad : new String[]{null, "", "true", "yes", "fresh-arm64-avd "})
            check(!UiGuard.allowed(bad, true, 35, hw, product, device, fingerprint, abi));
        check(!UiGuard.allowed(yes, false, 35, hw, product, device, fingerprint, abi));
        check(!UiGuard.allowed(yes, true, 34, hw, product, device, fingerprint, abi));
        check(!UiGuard.allowed(yes, true, 35, "physical", product, device, fingerprint, abi));
        check(!UiGuard.allowed(yes, true, 35, hw, "phone", device, fingerprint, abi));
        check(!UiGuard.allowed(yes, true, 35, hw, product, "phone", fingerprint, abi));
        check(!UiGuard.allowed(yes, true, 35, hw, product, device, "physical", abi));
        check(!UiGuard.allowed(yes, true, 35, hw, product, device, fingerprint, "x86_64"));

        Path root = Files.createDirectory(Paths.get("ui-guard"));
        check(UiGuard.clean(root, false, false));
        check(!UiGuard.clean(root.resolve("absent"), false, false));
        check(UiGuard.clean(root.resolve("absent"), true, false));
        for (String dir : new String[]{"cache", "code_cache", "no_backup", "files"})
            Files.createDirectory(root.resolve(dir));
        check(UiGuard.clean(root, false, false));
        Path cache = Files.createDirectory(root.resolve("cache/renderer"));
        check(!UiGuard.clean(root, false, false) && UiGuard.clean(root, false, true));
        Files.delete(cache);
        for (String path : new String[]{"no_backup/mm-chat", "no_backup/mm-chat-relay",
                "files/existing", "shared_prefs", "databases"}) {
            Path created = Files.createDirectory(root.resolve(path));
            check(!UiGuard.clean(root, false, false) && !UiGuard.clean(root, false, true));
            Files.delete(created);
        }
        Files.delete(root.resolve("files"));
        Files.createSymbolicLink(root.resolve("files"), Paths.get("cache"));
        check(!UiGuard.clean(root, false, false));
        System.out.println("PASS " + count + " emulator UI guard checks");
    }
}
