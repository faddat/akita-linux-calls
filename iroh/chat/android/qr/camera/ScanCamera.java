// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.Manifest;
import android.content.Context;
import android.content.pm.PackageManager;
import android.graphics.ImageFormat;
import android.graphics.Rect;
import android.hardware.camera2.CameraAccessException;
import android.hardware.camera2.CameraCaptureSession;
import android.hardware.camera2.CameraCharacteristics;
import android.hardware.camera2.CameraDevice;
import android.hardware.camera2.CameraManager;
import android.hardware.camera2.CaptureRequest;
import android.hardware.camera2.params.StreamConfigurationMap;
import android.media.Image;
import android.media.ImageReader;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.Looper;
import android.os.SystemClock;
import android.util.Size;

import java.util.Collections;
import java.util.concurrent.atomic.AtomicBoolean;

/** One rear-camera YUV stream. Camera ownership stays on the main thread. */
final class ScanCamera implements AutoCloseable {
    interface Listener {
        void frame(ScanFrame frame, String candidate);
        void unavailable();
    }

    private final Model.Profile mode;
    private Listener listener;
    private final Handler main = new Handler(Looper.getMainLooper());
    private final AtomicBoolean pending = new AtomicBoolean();
    private volatile boolean closed;
    private CameraDevice device;
    private CameraCaptureSession session;
    private ImageReader reader;
    private HandlerThread worker;
    private Handler frames;
    private int rotation;
    private boolean autoFocus;
    private long lastFrame; // Frame thread only.
    private boolean previewed;

    ScanCamera(Model.Profile mode, Listener listener) {
        this.mode = mode;
        this.listener = listener;
    }

    private static Size choose(CameraCharacteristics info) {
        StreamConfigurationMap map = info.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP);
        Size[] sizes = map == null ? null : map.getOutputSizes(ImageFormat.YUV_420_888);
        Size best = null;
        int score = Integer.MAX_VALUE;
        if (sizes != null) for (Size size : sizes) {
            int rank = ScanFrame.score(size.getWidth(), size.getHeight());
            if (rank < score) {
                best = size;
                score = rank;
            }
        }
        return best;
    }

    void open(Context app, int displayDegrees) {
        try {
            CameraManager manager = app.getSystemService(CameraManager.class);
            if (manager == null || app.checkSelfPermission(Manifest.permission.CAMERA)
                    != PackageManager.PERMISSION_GRANTED) { fail(); return; }
            for (String id : manager.getCameraIdList()) {
                CameraCharacteristics info = manager.getCameraCharacteristics(id);
                Integer facing = info.get(CameraCharacteristics.LENS_FACING);
                Integer sensor = info.get(CameraCharacteristics.SENSOR_ORIENTATION);
                if (facing == null || facing != CameraCharacteristics.LENS_FACING_BACK
                        || sensor == null) continue;
                Size size = choose(info);
                if (size == null) continue;
                rotation = ScanFrame.rotation(sensor, displayDegrees);
                int[] modes = info.get(CameraCharacteristics.CONTROL_AF_AVAILABLE_MODES);
                if (modes != null) for (int m : modes)
                    if (m == CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE) autoFocus = true;
                reader = ImageReader.newInstance(size.getWidth(), size.getHeight(),
                        ImageFormat.YUV_420_888, 2);
                worker = new HandlerThread("invite-preview");
                worker.start();
                frames = new Handler(worker.getLooper());
                reader.setOnImageAvailableListener(this::image, frames);
                // Keep platform callbacks on the main looper. Even a late open must close the device.
                manager.openCamera(id, deviceEvents, main);
                return;
            }
            fail();
        } catch (CameraAccessException | RuntimeException unavailable) {
            fail();
        }
    }

    private final CameraDevice.StateCallback deviceEvents = new CameraDevice.StateCallback() {
        @Override @SuppressWarnings("deprecation")
        public void onOpened(CameraDevice camera) {
            if (closed) { camera.close(); return; }
            device = camera;
            try {
                camera.createCaptureSession(Collections.singletonList(reader.getSurface()), stream, main);
            } catch (CameraAccessException | RuntimeException unavailable) {
                fail();
            }
        }

        @Override public void onDisconnected(CameraDevice camera) {
            camera.close();
            fail();
        }

        @Override public void onError(CameraDevice camera, int error) {
            camera.close();
            fail();
        }
    };

    private final CameraCaptureSession.StateCallback stream = new CameraCaptureSession.StateCallback() {
        @Override public void onConfigured(CameraCaptureSession configured) {
            if (closed) { configured.close(); return; }
            session = configured;
            try {
                CaptureRequest.Builder request = device.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW);
                request.addTarget(reader.getSurface());
                if (autoFocus) request.set(CaptureRequest.CONTROL_AF_MODE,
                        CaptureRequest.CONTROL_AF_MODE_CONTINUOUS_PICTURE);
                configured.setRepeatingRequest(request.build(), null, main);
            } catch (CameraAccessException | RuntimeException unavailable) {
                fail();
            }
        }

        @Override public void onConfigureFailed(CameraCaptureSession failed) {
            failed.close();
            fail();
        }
    };

    private void image(ImageReader source) {
        if (closed) return;
        try {
            ScanFrame frame;
            try (Image image = source.acquireLatestImage()) {
                long now = SystemClock.elapsedRealtime();
                if (image == null || pending.get() || now - lastFrame < 110) return;
                lastFrame = now;
                if (image.getFormat() != ImageFormat.YUV_420_888) throw new IllegalArgumentException();
                Rect crop = image.getCropRect();
                Image.Plane y = image.getPlanes()[0];
                frame = ScanFrame.read(y.getBuffer(), image.getWidth(), image.getHeight(),
                        y.getRowStride(), y.getPixelStride(), crop.left, crop.top,
                        crop.width(), crop.height(), rotation);
            }
            if (closed) return;
            // Show a preview before allowing a match. Bound the UI queue to one frame.
            String candidate = previewed ? QrCodec.decode(frame.pixels, frame.width, frame.height, mode) : null;
            previewed = true;
            pending.set(true);
            main.post(() -> {
                try {
                    if (!closed) listener.frame(frame, candidate);
                } finally {
                    pending.set(false);
                }
            });
        } catch (RuntimeException invalid) {
            main.post(this::fail);
        }
    }

    private void fail() {
        if (!closed) {
            Listener target = listener;
            close();
            target.unavailable();
        }
    }

    @Override public void close() {
        if (closed) return;
        closed = true;
        listener = null;
        if (session != null) session.close();
        if (device != null) device.close();
        if (reader != null) {
            reader.setOnImageAvailableListener(null, null);
            // Release the reader after any outstanding Image has been closed on its owner thread.
            if (frames == null || !frames.post(reader::close)) reader.close();
        }
        if (worker != null) worker.quitSafely();
    }
}
