// SPDX-License-Identifier: GPL-2.0-only
package org.manjaro.mobile.chat;

import android.Manifest;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.media.AudioAttributes;
import android.media.AudioFocusRequest;
import android.media.AudioFormat;
import android.media.AudioManager;
import android.media.AudioRecord;
import android.media.AudioRecordingConfiguration;
import android.media.AudioTrack;
import android.media.MediaRecorder;
import android.os.Build;
import android.os.Process;

/** Android adapter. Leave device volume, route, microphone mute and mode alone. */
final class VoiceDevice implements VoiceAudio.Device {
    private static final int RATE = VoiceAudio.RATE, PCM = AudioFormat.ENCODING_PCM_16BIT;
    private final Context app;
    private AudioManager manager;
    private AudioFocusRequest focus;
    private BroadcastReceiver noisy;
    private AudioRecord input;
    private AudioTrack output;

    VoiceDevice(Context context) { app = context.getApplicationContext(); }

    private static void require(boolean ok) {
        if (!ok) throw new IllegalStateException();
    }

    private static int bufferSize(int minimum) {
        // Never request a hardware queue longer than 200 ms.
        require(minimum > 0 && minimum <= RATE * 2 / 5);
        return Math.max(VoiceAudio.SAMPLES * 2 * 3, minimum);
    }

    private static AudioFormat format(int channels) {
        return new AudioFormat.Builder().setEncoding(PCM).setSampleRate(RATE)
                .setChannelMask(channels).build();
    }

    private void checkAccess() {
        require(!Thread.currentThread().isInterrupted()
                && app.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
                && !manager.isMicrophoneMute());
    }

    @Override public void open(Runnable interrupted) {
        try { Process.setThreadPriority(Process.THREAD_PRIORITY_AUDIO); }
        catch (SecurityException ignored) { /* Normal priority still works. */ }
        manager = app.getSystemService(AudioManager.class);
        checkAccess();
        AudioAttributes attributes = new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build();
        focus = new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
                .setAudioAttributes(attributes).setWillPauseWhenDucked(true)
                .setOnAudioFocusChangeListener(change -> {
                    if (change < 0) interrupted.run();
                }).build();
        require(manager.requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED);
        noisy = new BroadcastReceiver() {
            @Override public void onReceive(Context context, Intent intent) {
                if (AudioManager.ACTION_AUDIO_BECOMING_NOISY.equals(intent.getAction())) interrupted.run();
            }
        };
        IntentFilter filter = new IntentFilter(AudioManager.ACTION_AUDIO_BECOMING_NOISY);
        if (Build.VERSION.SDK_INT >= 33) app.registerReceiver(noisy, filter, Context.RECEIVER_NOT_EXPORTED);
        else app.registerReceiver(noisy, filter);
        checkAccess();
        int channels = AudioFormat.CHANNEL_OUT_MONO;
        output = new AudioTrack.Builder().setAudioAttributes(attributes)
                .setAudioFormat(format(channels)).setTransferMode(AudioTrack.MODE_STREAM)
                .setBufferSizeInBytes(bufferSize(AudioTrack.getMinBufferSize(RATE, channels, PCM))).build();
        require(output.getState() == AudioTrack.STATE_INITIALIZED);
        output.play();
        verify();
    }

    @Override public void verify() {
        checkAccess();
        require(output.getPlayState() == AudioTrack.PLAYSTATE_PLAYING);
        if (input != null) {
            require(input.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING);
            if (Build.VERSION.SDK_INT >= 29) {
                AudioRecordingConfiguration active = input.getActiveRecordingConfiguration();
                require(active == null || !active.isClientSilenced());
            }
        }
    }

    @Override public void record(boolean enabled) {
        if (!enabled) {
            releaseInput();
            return;
        }
        checkAccess();
        int channels = AudioFormat.CHANNEL_IN_MONO;
        input = new AudioRecord.Builder().setAudioSource(MediaRecorder.AudioSource.VOICE_COMMUNICATION)
                .setAudioFormat(format(channels))
                .setBufferSizeInBytes(bufferSize(AudioRecord.getMinBufferSize(RATE, channels, PCM))).build();
        require(input.getState() == AudioRecord.STATE_INITIALIZED);
        checkAccess();
        input.startRecording();
        verify();
    }

    @Override public int read(short[] samples, int offset, int count) {
        return input.read(samples, offset, count, AudioRecord.READ_NON_BLOCKING);
    }

    @Override public int write(short[] samples, int offset, int count) {
        return output.write(samples, offset, count, AudioTrack.WRITE_NON_BLOCKING);
    }

    private static void release(Runnable action) {
        try { action.run(); } catch (RuntimeException ignored) {}
    }

    private void releaseInput() {
        if (input != null) {
            release(input::stop);
            release(input::release);
            input = null;
        }
    }

    @Override public void close() {
        if (output != null) {
            // Pause/flush instead of draining a stream after hangup.
            release(output::pause);
            release(output::flush);
        }
        releaseInput();
        if (output != null) {
            release(output::release);
            output = null;
        }
        if (noisy != null) release(() -> app.unregisterReceiver(noisy));
        if (focus != null) release(() -> manager.abandonAudioFocusRequest(focus));
    }
}
