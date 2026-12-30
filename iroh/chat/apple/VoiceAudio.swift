// SPDX-License-Identifier: GPL-2.0-only
#if MM_VOICE
import AudioToolbox
import AVFAudio
import Foundation
import os
#if os(macOS)
import CoreAudio
#else
import UIKit
#endif

@MainActor final class AppleVoiceDevice: VoiceDevice {
    private var device: AudioRun?
    #if os(iOS) && !targetEnvironment(simulator)
    private var priorIdleSetting: Bool?
    #endif
    var permitted: Bool { AVAudioApplication.shared.recordPermission == .granted }

    func request(_ completion: @escaping @MainActor @Sendable (Bool) -> Void) {
        AVAudioApplication.requestRecordPermission { @Sendable granted in
            DispatchQueue.main.async { completion(granted) }
        }
    }

    func start(_ stream: VoiceStream, failure: @escaping @MainActor @Sendable () -> Void) {
        stop()
        #if os(iOS) && !targetEnvironment(simulator)
        // Keep the live mic state and End call control visible. Explicit
        // lock or background still ends the call through scenePhase.
        priorIdleSetting = UIApplication.shared.isIdleTimerDisabled
        UIApplication.shared.isIdleTimerDisabled = true
        #endif
        let run = AudioRun(stream: stream, failure: failure)
        device = run
        run.open()
    }

    func stop() {
        device?.end()
        device = nil
        #if os(iOS) && !targetEnvironment(simulator)
        if let priorIdleSetting {
            UIApplication.shared.isIdleTimerDisabled = priorIdleSetting
            self.priorIdleSetting = nil
        }
        #endif
    }
}

// Only actual device callbacks count. Muting still drains input buffers
// and a quiet peer still produces zero-filled output buffers.
struct AudioHeartbeat {
    var input: ContinuousClock.Instant
    var output: ContinuousClock.Instant

    init(now: ContinuousClock.Instant = .now) {
        input = now
        output = now
    }

    func stalled(now: ContinuousClock.Instant = .now) -> Bool {
        now - input >= .seconds(1) || now - output >= .seconds(1)
    }
}

// The lifecycle queue exclusively owns queue refs, observers and the audio
// session. Callbacks use their own serial queue and only the supplied buffers,
// capture epochs and thread-safe media gate. Never dispose inside a callback.
private final class AudioRun: @unchecked Sendable {
    private static let lifecycle = DispatchQueue(label: "org.manjaro.voice.lifecycle", qos: .userInitiated)
    private let callbacks = DispatchQueue(label: "org.manjaro.voice.buffers", qos: .userInteractive)
    private let stream: VoiceStream
    private let failure: @MainActor @Sendable () -> Void
    private let stopped = OSAllocatedUnfairLock(initialState: false)
    private let heartbeat = OSAllocatedUnfairLock(initialState: AudioHeartbeat())
    private var captureEpochs = [UInt: Int]()
    private var input: AudioQueueRef?
    private var output: AudioQueueRef?
    private var watchdog: DispatchSourceTimer?
    #if os(iOS)
    private var activated = false
    private var observers: [NSObjectProtocol] = []
    #else
    private var listeners: [(AudioObjectPropertyAddress, AudioObjectPropertyListenerBlock)] = []
    #endif

    init(stream: VoiceStream, failure: @escaping @MainActor @Sendable () -> Void) {
        self.stream = stream
        self.failure = failure
    }

    private struct Unavailable: Error {}
    private func require(_ status: OSStatus) throws {
        if status != noErr { throw Unavailable() }
    }

    func open() {
        stream.onClose { [weak self] in self?.end() }
        Self.lifecycle.async {
            guard self.stream.open else { return }
            do { try self.configure() } catch { self.end(failed: true) }
        }
    }

    private func configure() throws {
        guard stream.responsive(), AVAudioApplication.shared.recordPermission == .granted else { throw Unavailable() }
        #if os(iOS)
        let audio = AVAudioSession.sharedInstance()
        try audio.setCategory(.playAndRecord, mode: .voiceChat)
        try audio.setActive(true)
        activated = true
        guard audio.isInputAvailable else { throw Unavailable() }
        for name in [AVAudioSession.interruptionNotification, AVAudioSession.routeChangeNotification,
                     AVAudioSession.mediaServicesWereLostNotification, AVAudioSession.mediaServicesWereResetNotification] {
            let observer = NotificationCenter.default.addObserver(forName: name, object: nil, queue: nil) {
                @Sendable [weak self] event in
                if event.name == AVAudioSession.routeChangeNotification,
                   let reason = event.userInfo?[AVAudioSessionRouteChangeReasonKey] as? UInt,
                   reason == AVAudioSession.RouteChangeReason.categoryChange.rawValue { return }
                self?.end(failed: true)
            }
            observers.append(observer)
        }
        #else
        for selector in [kAudioHardwarePropertyDefaultInputDevice, kAudioHardwarePropertyDefaultOutputDevice] {
            var property = AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
                                                       mElement: kAudioObjectPropertyElementMain)
            let listener: AudioObjectPropertyListenerBlock = { @Sendable [weak self] _, _ in
                self?.end(failed: true)
            }
            try require(AudioObjectAddPropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject),
                                                            &property, Self.lifecycle, listener))
            listeners.append((property, listener))
        }
        #endif

        // The interleaved client format is exactly the wire format on Apple Silicon.
        var format = AudioStreamBasicDescription(mSampleRate: 16_000, mFormatID: kAudioFormatLinearPCM,
            mFormatFlags: kAudioFormatFlagIsSignedInteger | kAudioFormatFlagIsPacked,
            mBytesPerPacket: 2, mFramesPerPacket: 1, mBytesPerFrame: 2, mChannelsPerFrame: 1,
            mBitsPerChannel: 16, mReserved: 0)
        try require(AudioQueueNewInputWithDispatchQueue(&input, &format, 0, callbacks) {
            @Sendable [weak self] queue, buffer, _, _, _ in self?.record(queue, buffer)
        })
        try require(AudioQueueNewOutputWithDispatchQueue(&output, &format, 0, callbacks) {
            @Sendable [weak self] queue, buffer in self?.play(queue, buffer)
        })
        guard let input, let output else { throw Unavailable() }
        for queue in [input, output] {
            for _ in 0..<3 {
                var allocated: AudioQueueBufferRef?
                try require(AudioQueueAllocateBuffer(queue, UInt32(VoiceStream.bytes), &allocated))
                guard let buffer = allocated else { throw Unavailable() }
                if queue == output {
                    memset(buffer.pointee.mAudioData, 0, VoiceStream.bytes)
                    buffer.pointee.mAudioDataByteSize = UInt32(VoiceStream.bytes)
                }
                try require(AudioQueueEnqueueBuffer(queue, buffer, 0, nil))
            }
        }
        guard stream.responsive() else { throw Unavailable() }
        try require(AudioQueueStart(input, nil))
        guard stream.responsive() else { throw Unavailable() }
        try require(AudioQueueStart(output, nil))
        heartbeat.withLock { $0 = AudioHeartbeat() }
        let timer = DispatchSource.makeTimerSource(queue: Self.lifecycle)
        watchdog = timer
        timer.schedule(deadline: .now() + .milliseconds(200), repeating: .milliseconds(200))
        timer.setEventHandler { @Sendable [weak self] in
            guard let self else { return }
            if !self.stream.open { self.end(); return }
            if !self.stream.responsive() || self.heartbeat.withLock({ $0.stalled() }) ||
                AVAudioApplication.shared.recordPermission != .granted {
                self.end(failed: true)
            }
        }
        timer.resume()
    }

    private func record(_ queue: AudioQueueRef, _ buffer: AudioQueueBufferRef) {
        guard stream.open else { return }
        guard stream.responsive(), AVAudioApplication.shared.recordPermission == .granted else {
            return end(failed: true)
        }
        let n = Int(buffer.pointee.mAudioDataByteSize)
        guard n > 0, n <= VoiceStream.bytes, n.isMultiple(of: 2) else { return end(failed: true) }
        heartbeat.withLock { $0.input = .now }
        let id = UInt(bitPattern: buffer)
        if let epoch = captureEpochs[id], epoch != 0, epoch == stream.epoch {
            stream.capture(Data(bytes: buffer.pointee.mAudioData, count: n), epoch: epoch)
        }
        // Discard initial capture buffers and any captured across a mute boundary.
        captureEpochs[id] = stream.epoch
        if stream.open && AudioQueueEnqueueBuffer(queue, buffer, 0, nil) != noErr { end(failed: true) }
    }

    private func play(_ queue: AudioQueueRef, _ buffer: AudioQueueBufferRef) {
        guard stream.open else { return }
        guard stream.responsive() else { return end(failed: true) }
        heartbeat.withLock { $0.output = .now }
        let bytes = buffer.pointee.mAudioData
        if let frame = stream.playback() {
            frame.copyBytes(to: bytes.assumingMemoryBound(to: UInt8.self), count: VoiceStream.bytes)
        } else {
            memset(bytes, 0, VoiceStream.bytes)
        }
        buffer.pointee.mAudioDataByteSize = UInt32(VoiceStream.bytes)
        if stream.open && AudioQueueEnqueueBuffer(queue, buffer, 0, nil) != noErr { end(failed: true) }
    }

    func end(failed: Bool = false) {
        let first = stopped.withLock { value in
            guard !value else { return false }
            value = true
            return true
        }
        guard first else { return }
        stream.close()
        Self.lifecycle.async { self.dispose() }
        if failed { DispatchQueue.main.async(execute: failure) }
    }

    private func dispose() {
        watchdog?.cancel()
        watchdog = nil
        #if os(iOS)
        for token in observers { NotificationCenter.default.removeObserver(token) }
        observers.removeAll()
        #else
        for (var property, listener) in listeners {
            AudioObjectRemovePropertyListenerBlock(AudioObjectID(kAudioObjectSystemObject),
                                                   &property, Self.lifecycle, listener)
        }
        listeners.removeAll()
        #endif
        for queue in [input, output].compactMap({ $0 }) {
            AudioQueueStop(queue, true)
            AudioQueueDispose(queue, true)
        }
        input = nil
        output = nil
        #if os(iOS)
        if activated {
            try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
            activated = false
        }
        #endif
    }
}
#endif
