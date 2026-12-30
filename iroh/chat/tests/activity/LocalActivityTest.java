// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import static org.junit.Assert.*;

import android.content.ContentValues;
import android.content.Intent;
import android.net.ConnectivityManager;
import android.net.LinkAddress;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.NetworkInfo;
import android.net.Uri;
import android.os.ParcelFileDescriptor;
import android.system.ErrnoException;
import android.system.OsConstants;
import android.system.StructStat;
import android.view.View;
import android.view.ViewGroup;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.RadioButton;
import android.widget.TextView;

import org.junit.Test;
import org.junit.runner.RunWith;
import org.robolectric.Robolectric;
import org.robolectric.RobolectricTestRunner;
import org.robolectric.android.controller.ActivityController;
import org.robolectric.annotation.Config;
import org.robolectric.annotation.Implementation;
import org.robolectric.annotation.Implements;
import org.robolectric.annotation.LooperMode;
import org.robolectric.shadow.api.Shadow;
import org.robolectric.shadows.ShadowActivity;
import org.robolectric.shadows.ShadowConnectivityManager;
import org.robolectric.shadows.ShadowLooper;
import org.robolectric.shadows.ShadowNetwork;
import org.robolectric.shadows.ShadowNetworkCapabilities;
import org.robolectric.shadows.ShadowNetworkInfo;

import java.io.File;
import java.io.InputStream;
import java.net.InetAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Base64;
import java.util.HexFormat;
import java.util.concurrent.TimeUnit;
import java.util.function.BooleanSupplier;

@RunWith(RobolectricTestRunner.class)
@Config(
        sdk = 35,
        shadows = {LocalActivityTest.LocalLinux.class})
@LooperMode(LooperMode.Mode.PAUSED)
public class LocalActivityTest {
    // Robolectric supplies 0777 and uid 0 even when the temporary app folder
    // has mode 0700. Report real POSIX mode bits and map the temporary
    // directory owner to the simulated app UID. Only the two app-specific
    // paths inside this private test home can use this mapping.
    @Implements(className = "libcore.io.Linux", isInAndroidSdk = false)
    public static final class LocalLinux extends org.robolectric.shadows.ShadowLinux {
        @Override
        @Implementation
        protected StructStat lstat(String path) throws ErrnoException {
            if (path != null
                    && (path.endsWith("/no_backup/mm-chat")
                            || path.endsWith("/no_backup/mm-chat-relay"))) {
                try {
                    Path root = Path.of(System.getProperty("java.io.tmpdir")).toRealPath();
                    Path file = Path.of(path);
                    if (!file.getParent().toRealPath().startsWith(root))
                        throw new java.io.IOException();
                    java.util.Map<String, Object> m =
                            Files.readAttributes(
                                    file,
                                    "unix:mode,uid,gid",
                                    java.nio.file.LinkOption.NOFOLLOW_LINKS);
                    int uid =
                            m.get("uid").equals(Files.getAttribute(root, "unix:uid"))
                                    ? android.os.Process.myUid()
                                    : -1;
                    return new StructStat(
                            0,
                            0,
                            (Integer) m.get("mode"),
                            1,
                            uid,
                            (Integer) m.get("gid"),
                            0,
                            0,
                            0,
                            0,
                            0,
                            0,
                            0);
                } catch (java.io.IOException e) {
                    throw new ErrnoException("lstat", OsConstants.EACCES);
                }
            }
            return super.lstat(path);
        }
    }

    <T extends View> T widget(View root, Class<T> cls) {
        if (cls.isInstance(root)
                && (!(root instanceof ImageView)
                        || "Private invite QR code".equals(root.getContentDescription())))
            return cls.cast(root);
        if (root instanceof ViewGroup) {
            ViewGroup p = (ViewGroup) root;
            for (int i = 0; i < p.getChildCount(); i++) {
                T child = widget(p.getChildAt(i), cls);
                if (child != null) return child;
            }
        }
        return null;
    }

    private record OwnInvite(String ticket, byte[] png) {}

    OwnInvite invite() throws Exception {
        tap("Copy invite");
        android.content.ClipboardManager cb =
                app.getSystemService(android.content.ClipboardManager.class);
        android.content.ClipData clip = cb.getPrimaryClip();
        assertTrue(
                clip.getDescription().getExtras().getBoolean("android.content.extra.IS_SENSITIVE"));
        String ticket = clip.getItemAt(0).getText().toString();
        cb.clearPrimaryClip();
        assertTrue(ticket.matches("mm1\\.[A-Za-z0-9_-]{72}"));
        tap("Show QR");
        android.app.Dialog dialog = org.robolectric.shadows.ShadowDialog.getLatestDialog();
        assertTrue(dialog.isShowing());
        assertTrue(
                (dialog.getWindow().getAttributes().flags
                                & android.view.WindowManager.LayoutParams.FLAG_SECURE)
                        != 0);
        ImageView qr = widget(dialog.getWindow().getDecorView(), ImageView.class);
        assertNotNull(qr);
        android.graphics.Bitmap b =
                ((android.graphics.drawable.BitmapDrawable) qr.getDrawable()).getBitmap();
        assertTrue(b.getWidth() == QrCodec.SIZE && b.getHeight() == QrCodec.SIZE);
        int[] rgb = new int[QrCodec.SIZE * QrCodec.SIZE];
        b.getPixels(rgb, 0, QrCodec.SIZE, 0, 0, QrCodec.SIZE, QrCodec.SIZE);
        assertTrue(
                ticket.equals(QrCodec.decode(rgb, QrCodec.SIZE, QrCodec.SIZE, Model.Profile.LAN)));
        java.io.ByteArrayOutputStream png = new java.io.ByteArrayOutputStream();
        assertTrue(b.compress(android.graphics.Bitmap.CompressFormat.PNG, 100, png));
        assertTrue(png.size() > 0 && png.size() <= 256 * 1024);
        dialog.dismiss();
        System.out.println("QR");
        return new OwnInvite(ticket, png.toByteArray());
    }

    String idOf(String ticket) {
        byte[] raw = Base64.getUrlDecoder().decode(ticket.substring(4));
        assertTrue(
                raw.length == 54 && raw[32] == 127 && raw[33] == 0 && raw[34] == 0 && raw[35] == 1);
        String id = HexFormat.of().formatHex(raw, 0, 32);
        assertNotNull(find(id));
        return id;
    }

    /** One local PNG exposed to the production resolver through the test framework. */
    public static final class Picture extends android.content.ContentProvider {
        static final String AUTHORITY = "org.manjaro.mobile.chat.fixture";
        static final Uri DOCUMENT = Uri.parse("content://" + AUTHORITY + "/invite.png");
        private Path picture;

        @Override
        public boolean onCreate() {
            return true;
        }

        @Override
        public String getType(Uri uri) {
            return "image/png";
        }

        @Override
        public ParcelFileDescriptor openFile(Uri uri, String mode)
                throws java.io.FileNotFoundException {
            if (!DOCUMENT.equals(uri) || !"r".equals(mode) || picture == null)
                throw new java.io.FileNotFoundException();
            return ParcelFileDescriptor.open(picture.toFile(), ParcelFileDescriptor.MODE_READ_ONLY);
        }

        @Override
        public android.database.Cursor query(
                Uri uri, String[] fields, String where, String[] params, String sort) {
            throw new UnsupportedOperationException();
        }

        @Override
        public Uri insert(Uri uri, ContentValues values) {
            throw new UnsupportedOperationException();
        }

        @Override
        public int delete(Uri uri, String where, String[] params) {
            throw new UnsupportedOperationException();
        }

        @Override
        public int update(Uri uri, ContentValues values, String where, String[] params) {
            throw new UnsupportedOperationException();
        }
    }

    record Code(String peer, byte[] png) {}

    Code readCode(InputStream from) throws Exception {
        String header = new String(from.readNBytes(72), StandardCharsets.US_ASCII);
        assertTrue(header.matches("[0-9a-f]{72}"));
        int size = Integer.parseInt(header.substring(64), 16);
        assertTrue(size > 0 && size <= 256 * 1024);
        byte[] png = from.readNBytes(size);
        assertTrue(png.length == size);
        return new Code(header.substring(0, 64), png);
    }

    String importMacCode(ActivityController<MainActivity> scene, InputStream from, Path base)
            throws Exception {
        Code code = readCode(from);
        Picture provider = Robolectric.setupContentProvider(Picture.class, Picture.AUTHORITY);
        Path path = Files.createTempFile(base, "picture-", ".png");
        try {
            Files.write(path, code.png());
            provider.picture = path;
            var request = beginPicker(scene);
            scene.restart().start();
            app.onActivityResult(
                    request.requestCode,
                    android.app.Activity.RESULT_OK,
                    new Intent().setData(Picture.DOCUMENT));
            scene.resume().visible();
            tickUntil("import", () -> find("Remove invite") != null && find(LOOP) != null);
            assertTrue(((RadioButton) find(LOOP)).isChecked());
            System.out.println("import");
            return code.peer();
        } finally {
            provider.picture = null;
            Files.deleteIfExists(path);
        }
    }

    // Pipes carry the Mac image, Android hello and barriers. All messages
    // and delivery receipts travel exclusively over the Iroh connection.
    static void barrier(java.io.InputStream in, java.io.OutputStream out, int stage)
            throws Exception {
        out.write(stage);
        out.flush();
        assertTrue(in.read() == stage);
    }

    void beforeMessages(InputStream from, java.io.OutputStream to, boolean caller)
            throws Exception {}

    void afterMessages(InputStream from, java.io.OutputStream to, boolean caller)
            throws Exception {}

    void cross(ActivityController<MainActivity> scene) throws Exception {
        Path base = Path.of(System.getProperty("java.io.tmpdir"));
        Path root = Files.createTempDirectory(base, "private-mac-").toRealPath();
        ProcessBuilder pb = new ProcessBuilder(System.getProperty("mac.peer"), "activity");
        pb.directory(root.toFile());
        pb.environment().clear();
        pb.environment().put("PATH", "/usr/bin:/bin:/usr/sbin:/sbin");
        for (String key : new String[] {"CFFIXED_USER_HOME", "TMPDIR", "HOME"})
            pb.environment().put(key, root.toString());
        Process p = pb.redirectError(ProcessBuilder.Redirect.DISCARD).start();
        try {
            java.io.InputStream from = p.getInputStream();
            java.io.OutputStream to = p.getOutputStream();
            String peer = importMacCode(scene, from, base);
            tap("Start sharing");
            tickUntil("Direct start", () -> find("Copy invite") != null);
            assertNotNull(
                    find(
                            "Keep this app visible. Switching to another full-screen app ends"
                                    + " sharing and expires this invite."));
            System.out.println("sharing");
            OwnInvite own = invite();
            String ticket = own.ticket(), id = idOf(ticket);
            String invite =
                    widget(app.getWindow().getDecorView(), EditText.class).getText().toString();
            // The Mac must decode the actual QR dialog bitmap to dial Android.
            String size = String.format(java.util.Locale.ROOT, "%08x", own.png().length);
            to.write((id + size).getBytes(StandardCharsets.US_ASCII));
            to.write(own.png());
            to.flush();
            assertTrue(peer.matches("[0-9a-f]{64}") && !peer.equals(id));
            assertTrue(invite.matches("mm1\\.[A-Za-z0-9_-]{72}"));
            byte[] raw = Base64.getUrlDecoder().decode(invite.substring(4));
            assertTrue(
                    raw.length == 54
                            && raw[32] == 127
                            && raw[33] == 0
                            && raw[34] == 0
                            && raw[35] == 1);
            assertTrue(peer.equals(HexFormat.of().formatHex(raw, 0, 32)));
            final String shortText = "សួស្តី 🌿\nHello!", longText = "🌏".repeat(1024);
            for (int i = 0; i < 3; i++) {
                if (i == 0) {
                    // The first attempt must use only the invite in the editor,
                    // filled by QR import. The Mac declines it.
                    tap("Connect");
                    tickUntil(
                            "decline",
                            () -> find("Request declined.") != null && find("Connect") != null);
                    barrier(from, to, 4);
                    System.out.println("decline");
                    continue;
                }
                boolean caller = i == 2;
                if (caller) {
                    widget(app.getWindow().getDecorView(), EditText.class).setText(invite);
                    tap("Connect");
                    tickUntil("outgoing approval", () -> find("IDs match · Open chat") != null);
                } else {
                    tickUntil("request", () -> find("Incoming request") != null);
                }
                assertNotNull(find(peer));
                assertNotNull(find(id));

                tap(caller ? "IDs match · Open chat" : "IDs match · Accept");
                tickUntil("chat", () -> find("Send") != null);
                barrier(from, to, 1);
                beforeMessages(from, to, caller);
                for (int j = 0; j < 2; j++) {
                    String body = j == 0 ? shortText : longText;
                    if ((j == 0) == caller) {
                        EditText field = widget(app.getWindow().getDecorView(), EditText.class);
                        assertTrue(field != null && field.getText().length() == 0);
                        field.setText(body);
                        tap("Send");
                        tickUntil("delivery", () -> find("Delivered") != null);
                    } else {
                        tickUntil("receive", () -> find(body) != null);
                    }
                    assertNotNull(find(body));
                    barrier(from, to, 2 + j);
                }
                afterMessages(from, to, caller);
                if (!caller) tap("End chat");
                tickUntil("end", () -> find("Connect") != null);
                assertNull(find(shortText));
                assertNull(find(longText));
                barrier(from, to, 4);
                System.out.println(caller ? "outgoing" : "incoming");
            }
            barrier(from, to, 5);
            assertTrue(p.waitFor(6, TimeUnit.SECONDS) && p.exitValue() == 0);
            scene.pause().stop();
            scene.restart().start().resume().visible();
            tickUntil("restart", () -> find(LOOP) != null);
            assertNull(find("Copy invite"));
            tap(LOOP);
            tap("Start sharing");
            tickUntil("reshare", () -> find("Copy invite") != null);
            String rotated = invite().ticket();
            assertTrue(!ticket.equals(rotated) && idOf(rotated).equals(id));
            tap("Stop");
            assertFalse(new File(app.getNoBackupFilesDir(), "mm-chat-relay").exists());
            System.out.println("restart");
        } finally {
            if (p.isAlive()) p.destroyForcibly();
            p.waitFor(5, TimeUnit.SECONDS);
        }
    }

    @SuppressWarnings("deprecation")
    ShadowActivity.IntentForResult beginPicker(ActivityController<MainActivity> scene)
            throws Exception {
        tap("Import QR image");
        ShadowActivity window = Shadow.extract(app);
        var request = window.getNextStartedActivityForResult();
        assertNotNull(request);
        assertEquals(Intent.ACTION_OPEN_DOCUMENT, request.intent.getAction());
        assertTrue(request.intent.getBooleanExtra(Intent.EXTRA_LOCAL_ONLY, false));
        scene.pause().stop();
        return request;
    }

    @SuppressWarnings("deprecation")
    void cancelPicker(ActivityController<MainActivity> scene, Runnable whileHidden)
            throws Exception {
        var request = beginPicker(scene);
        whileHidden.run();
        scene.restart().start();
        app.onActivityResult(request.requestCode, android.app.Activity.RESULT_CANCELED, null);
        scene.resume().visible();
        tickUntil(
                "picker cancellation", () -> find("Import QR image") != null && find(LOOP) != null);
    }

    static final String LOOP = "Loopback test   127.0.0.1";

    @SuppressWarnings("deprecation")
    void picker(ActivityController<MainActivity> scene) throws Exception {
        // This address exists only in the framework shadow. Never start an endpoint on it.
        final String wlan = "Wi-Fi   192.168.53.2";
        ConnectivityManager service =
                app.getApplicationContext().getSystemService(ConnectivityManager.class);
        ShadowConnectivityManager mgr = Shadow.extract(service);
        Network network = ShadowNetwork.newInstance(77);
        NetworkInfo info =
                ShadowNetworkInfo.newInstance(
                        NetworkInfo.DetailedState.CONNECTED,
                        ConnectivityManager.TYPE_WIFI,
                        0,
                        true,
                        true);
        mgr.addNetwork(network, info);
        NetworkCapabilities caps = ShadowNetworkCapabilities.newInstance();
        ShadowNetworkCapabilities cap = Shadow.extract(caps);
        cap.addTransportType(NetworkCapabilities.TRANSPORT_WIFI);
        mgr.setNetworkCapabilities(network, caps);
        LinkProperties props = new LinkProperties();
        props.setInterfaceName("wlan0");
        LinkAddress addr =
                LinkAddress.class
                        .getConstructor(InetAddress.class, int.class)
                        .newInstance(
                                InetAddress.getByAddress(
                                        new byte[] {(byte) 192, (byte) 168, 53, 2}),
                                24);
        props.setLinkAddresses(java.util.List.of(addr));
        mgr.setLinkProperties(network, props);
        tap("Refresh");
        tickUntil("second address", () -> find(wlan) != null);
        tap(LOOP);
        cancelPicker(scene, () -> {});
        assertNotNull(find(wlan));
        assertTrue(((RadioButton) find(LOOP)).isChecked());
        tap(wlan);
        assertTrue(((RadioButton) find(wlan)).isChecked());
        cancelPicker(scene, () -> mgr.removeNetwork(network));
        assertNull(find(wlan));
        assertFalse(find("Start sharing").isEnabled());
        assertFalse(((RadioButton) find(LOOP)).isChecked());
        tap(LOOP);
        assertTrue(((RadioButton) find(LOOP)).isChecked());
        assertTrue(find("Start sharing").isEnabled());
    }

    MainActivity app;

    View match(View v, String name) {
        if (v instanceof TextView && ((TextView) v).getText().toString().equals(name)) return v;
        if (v instanceof ViewGroup) {
            ViewGroup p = (ViewGroup) v;
            for (int i = 0; i < p.getChildCount(); ++i) {
                View w = match(p.getChildAt(i), name);
                if (w != null) return w;
            }
        }
        return null;
    }

    View find(String name) {
        return match(app.getWindow().getDecorView(), name);
    }

    void tickUntil(String phase, BooleanSupplier yes) throws Exception {
        long end = System.nanoTime() + TimeUnit.SECONDS.toNanos(9);
        while (!yes.getAsBoolean()) {
            if (System.nanoTime() > end) fail(phase);
            Thread.sleep(25);
            ShadowLooper.idleMainLooper(25, TimeUnit.MILLISECONDS);
        }
    }

    void tap(String name) throws Exception {
        tickUntil("button " + name, () -> find(name) != null && find(name).isEnabled());
        assertTrue(find(name).performClick());
    }

    void checkInternet(boolean peer, boolean canStart) {
        String button = peer ? "Start Internet peer mode" : "Start Internet relay";
        String voice = peer ? "Allow test calls" : "Allow test calls over relay";
        assertNotNull(find("Internet required"));
        assertNotNull(find("This device contacts n0 only when you tap " + button + "."));
        assertNotNull(find("Both devices must enable this. Iroh uses a public relay for setup and may "
                + "keep using it. After the inviter accepts, each person can see the other’s public "
                + "and local IP addresses. Share only with someone you trust."));
        assertNotNull(find(button));
        assertEquals(canStart, find(button).isEnabled());
        assertNull(find(peer ? "Start Internet relay" : "Start Internet peer mode"));
        assertNull(find("Nearby hotspot"));
        if (VoiceFeature.ENABLED) {
            assertTrue(find(voice) instanceof CheckBox);
            assertFalse(((CheckBox) find(voice)).isChecked());
        } else {
            assertNull(find(voice));
        }
        assertNull(find(peer ? "Allow test calls over relay" : "Allow test calls"));
        CheckBox direct = (CheckBox) find("Try a direct connection");
        assertNotNull(direct);
        assertFalse(direct.isSaveEnabled());
        assertEquals(peer, direct.isChecked());
    }

    @Test
    public void chat() throws Exception {
        try (ActivityController<MainActivity> scene =
                Robolectric.buildActivity(MainActivity.class).setup()) {
            app = scene.get();
            final String local = LOOP;
            tickUntil("addresses", () -> find(local) != null);
            assertNotNull(find("Import QR image"));
            final String direct = "Try a direct connection";
            assertNull(find(direct));
            tap("Internet relay");
            checkInternet(false, true);
            tap(direct);
            checkInternet(true, true);
            // Leave before Start. Only the separate, fully shadowed fixture
            // exercises an Internet start in this suite.
            tap("Local network");
            assertNull(find(direct));
            tap("Internet relay");
            checkInternet(false, true);
            tap("Local network");
            tap(local);
            assertTrue(((RadioButton) find(local)).isChecked());
            picker(scene);
            System.out.println("\nsetup");
            cross(scene);
        }
    }
}
