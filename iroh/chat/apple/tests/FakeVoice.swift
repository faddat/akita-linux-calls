// SPDX-License-Identifier: GPL-2.0-only
#if MM_VOICE
import Foundation

// Test targets only. Fixed PCM sent to and expected from the Android fixture.
// Never touches an audio device, requests permission or saves frames.
@MainActor final class FakeVoiceDevice: VoiceDevice {
    private static func frame(_ factor: Int) -> Data {
        var bytes = Data(capacity: VoiceStream.bytes)
        for index in 0..<320 {
            var value = Int16((index * factor % 511) - 255).littleEndian
            withUnsafeBytes(of: &value) { bytes.append(contentsOf: $0) }
        }
        return bytes
    }

    static let apple = frame(97)
    static let android = frame(73)
    private(set) var opens = 0
    private(set) var closes = 0
    private(set) var matched = 0
    private(set) var mismatched = 0
    private(set) var sent = 0
    private(set) var requests = 0
    private(set) var stream: VoiceStream?
    private(set) var failure: (@MainActor @Sendable () -> Void)?
    private var clock: Task<Void, Never>?
    private var callbacks = [@MainActor @Sendable (Bool) -> Void]()
    var active: Bool { stream != nil }
    var automatic = true
    var autoGrant = true
    var permitted = true

    func request(_ completion: @escaping @MainActor @Sendable (Bool) -> Void) {
        requests += 1
        if autoGrant { completion(permitted) } else { callbacks.append(completion) }
    }

    func resolve(_ granted: Bool) { callbacks.removeFirst()(granted) }

    func start(_ stream: VoiceStream, failure: @escaping @MainActor @Sendable () -> Void) {
        precondition(!active && stream.open && permitted)
        opens += 1
        self.stream = stream
        self.failure = failure
        guard automatic else { return }
        clock = Task { [weak self, weak stream] in
            while !Task.isCancelled {
                do { try await Task.sleep(for: .milliseconds(20)) } catch { return }
                guard let self, let stream, self.stream === stream else { return }
                self.tick()
            }
        }
    }

    func tick() {
        guard let stream, stream.open else { return }
        if !permitted { failure?(); return }
        let epoch = stream.epoch
        if epoch != 0 {
            stream.capture(Self.apple, epoch: epoch)
            sent += 1
        }
        if let incoming = stream.playback() {
            if incoming == Self.android { matched += 1 } else { mismatched += 1 }
        }
    }

    func stop() {
        guard active else { return }
        clock?.cancel()
        clock = nil
        stream = nil
        failure = nil
        closes += 1
    }
}
#endif
