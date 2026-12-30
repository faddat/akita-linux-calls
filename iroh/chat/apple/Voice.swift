// SPDX-License-Identifier: GPL-2.0-only
#if MM_VOICE
import Combine
import Foundation
import os

@MainActor protocol VoiceDevice: AnyObject {
    var permitted: Bool { get }
    func request(_ completion: @escaping @MainActor @Sendable (Bool) -> Void)
    func start(_ stream: VoiceStream, failure: @escaping @MainActor @Sendable () -> Void)
    func stop()
}

// A per-call gate shared by the bridge worker and the audio callbacks.
// Neither queue waits for the main thread. No audio enters SwiftUI state.
final class VoiceStream: Sendable {
    static let bytes = 640
    let session: String
    let call: Int
    let peer: String
    enum Health { case closed, stalled, receiving, missing }

    private struct Frame {
        let time: ContinuousClock.Instant
        let data: Data
    }

    private struct State {
        var open = true
        var release: (@Sendable () -> Void)?
        var muted = false
        var epoch = 1
        var partial = Data()
        var partialBegan = ContinuousClock.now
        var sending = [Frame]()
        var receiving = [Frame]()
        var lastSequence: UInt64?
        var foreground = ContinuousClock.now
        var lastIncoming = ContinuousClock.now

        func responsive(_ now: ContinuousClock.Instant) -> Bool {
            open && now - foreground < .seconds(2)
        }
    }
    private let state = OSAllocatedUnfairLock(initialState: State())

    init(session: String, call: Int, peer: String) {
        self.session = session
        self.call = call
        self.peer = peer
    }

    var open: Bool { state.withLock { $0.open } }
    func responsive(now: ContinuousClock.Instant = .now) -> Bool {
        state.withLock { $0.responsive(now) }
    }

    // Only the foreground UI can renew the deadline. An expired call must
    // end even if the main actor wakes up before the next device check.
    @MainActor func pulse(now: ContinuousClock.Instant) -> Health {
        state.withLock { s in
            guard s.open else { return .closed }
            guard s.responsive(now) else { return .stalled }
            s.foreground = now
            return now - s.lastIncoming >= .seconds(5) ? .missing : .receiving
        }
    }
    // A mute transition invalidates even the buffers already handed to the hardware.
    var epoch: Int { state.withLock { $0.open && !$0.muted ? $0.epoch : 0 } }

    func suppress(_ mute: Bool) {
        state.withLock {
            guard $0.muted != mute else { return }
            $0.muted = mute
            $0.epoch += 1
            $0.partial.removeAll()
            $0.sending.removeAll()
        }
    }

    // The bridge can stop native queues even when the main actor is busy.
    func onClose(_ release: @escaping @Sendable () -> Void) {
        let closed = state.withLock { s in
            guard s.open else { return true }
            s.release = release
            return false
        }
        if closed { release() }
    }

    func close() {
        let release = state.withLock {
            $0.open = false
            $0.partial.removeAll()
            $0.sending.removeAll()
            $0.receiving.removeAll()
            let callback = $0.release
            $0.release = nil
            return callback
        }
        release?()
    }

    func capture(_ data: Data, epoch: Int, now: ContinuousClock.Instant = .now) {
        guard !data.isEmpty, data.count <= Self.bytes, data.count.isMultiple(of: 2) else { return }
        state.withLock { s in
            guard s.responsive(now) && !s.muted && s.epoch == epoch else { return }
            if now - s.partialBegan > .milliseconds(80) { s.partial.removeAll() }
            if s.partial.isEmpty { s.partialBegan = now }
            s.partial.append(data)
            guard s.partial.count >= Self.bytes else { return }
            if s.sending.count == 3 { s.sending.removeFirst() }
            s.sending.append(Frame(time: s.partialBegan, data: Data(s.partial.prefix(Self.bytes))))
            s.partial.removeFirst(Self.bytes)
            s.partialBegan = now
        }
    }

    // Called by the same serial worker as all other Bridge submissions. The
    // final mute check and the nonblocking C command submission are atomic.
    func transmit(now: ContinuousClock.Instant = .now, _ send: @Sendable (Command) -> Bool) -> Bool {
        state.withLock { s in
            guard s.responsive(now) && !s.muted else { return true }
            while !s.sending.isEmpty {
                let frame = s.sending.removeFirst()
                if now - frame.time > .milliseconds(80) { continue }
                return send(Command(type: "voice_frame", session: session, call: call,
                                    data: frame.data.base64EncodedString()))
            }
            return true
        }
    }

    func receive(_ event: Event, now: ContinuousClock.Instant = .now) {
        guard event.type == "voice_frame", event.session == session, event.call == call, let number = event.seq,
              let text = event.data, text.utf8.count == 856,
              let data = Data(base64Encoded: text), data.count == Self.bytes else { return }
        state.withLock { s in
            guard s.responsive(now), s.lastSequence.map({ number > $0 }) ?? true else { return }
            s.lastSequence = number
            s.lastIncoming = now
            if s.receiving.count == 3 { s.receiving.removeFirst() }
            s.receiving.append(Frame(time: now, data: data))
        }
    }

    func playback(now: ContinuousClock.Instant = .now) -> Data? {
        state.withLock { s in
            while s.responsive(now) && !s.receiving.isEmpty {
                let frame = s.receiving.removeFirst()
                if now - frame.time <= .milliseconds(80) { return frame.data }
            }
            return nil
        }
    }
}

final class VoiceWire: Sendable {
    private let channel = OSAllocatedUnfairLock<VoiceStream?>(initialState: nil)
    var current: VoiceStream? { channel.withLock { $0 } }

    func replace(_ next: VoiceStream?) {
        channel.withLock { current in
            current?.close()
            current = next
        }
    }

    // Close the media gate as soon as the worker sees a terminal event.
    func poll(_ event: Event) -> Bool {
        if event.type == "voice_frame" {
            current?.receive(event)
            return true
        }
        guard let active = current else { return false }
        if event.type == "disconnected" || event.type == "stopped" || event.type == "error" {
            active.close()
        } else if event.type == "voice", event.peer == active.peer, event.session == active.session,
                  (event.state == "ended" && event.call == active.call) ||
                  (event.state == "unavailable" && event.call == 0) {
            active.close()
        }
        return false
    }
}

@MainActor final class VoiceCall: ObservableObject {
    enum Phase: Hashable {
        case unavailable, waiting, ready, askingCall, requesting, dialing
        case ringing, askingAnswer, answering, active, ending
    }
    enum Action { case call, answer, toggleMute, end }

    // A rendered button belongs to one particular presentation, even when
    // a later call or mute round trip restores the same visible labels.
    struct Controls: Hashable {
        let id: UUID
        let phase: Phase
        let muted, mutePending, foreground: Bool
        fileprivate let session: String?
        fileprivate let call: Int?
        fileprivate let permission: UUID?
    }

    private var controlID = UUID()
    @Published private(set) var phase = Phase.unavailable {
        didSet { controlID = UUID() }
    }
    @Published private(set) var muted = false
    @Published private(set) var mutePending = false {
        didSet { if oldValue != mutePending { controlID = UUID() } }
    }
    @Published private(set) var noIncomingAudio = false
    @Published private(set) var notice: String?
    private let audio: any VoiceDevice
    private let wire: VoiceWire
    private let submit: (Command) -> Void
    private let fault: () -> Void
    private let ackTimeout: Duration
    private var peer: String?
    private var session: String?
    private var callID: Int?
    // Each side allocates increasing IDs of its own parity within a session.
    private var lastCall = [0, 0]
    private var permission: UUID?
    private var deferredGrant = false
    @Published private var foreground = true {
        didSet { if oldValue != foreground { controlID = UUID() } }
    }
    private var deadline: Task<Void, Never>?
    private var monitor: Task<Void, Never>?

    init(audio: any VoiceDevice, wire: VoiceWire, submit: @escaping (Command) -> Void,
         fault: @escaping () -> Void, ackTimeout: Duration = .seconds(5)) {
        self.audio = audio
        self.wire = wire
        self.submit = submit
        self.fault = fault
        self.ackTimeout = ackTimeout
    }

    var controls: Controls {
        Controls(id: controlID, phase: phase, muted: muted, mutePending: mutePending,
                 foreground: foreground, session: session, call: callID, permission: permission)
    }

    func perform(_ action: Action, for rendered: Controls) {
        guard foreground, rendered == controls else { return }
        switch action {
        case .call: call()
        case .answer: answer()
        case .toggleMute: toggleMute()
        case .end: end()
        }
    }

    private func closeMedia() {
        permission = nil
        deferredGrant = false
        deadline?.cancel()
        deadline = nil
        monitor?.cancel()
        monitor = nil
        noIncomingAudio = false
        wire.replace(nil)
        audio.stop()
        mutePending = false
        muted = false
    }

    func reset() {
        closeMedia()
        peer = nil
        session = nil
        callID = nil
        lastCall = [0, 0]
        notice = nil
        phase = .unavailable
    }

    func connected(to peer: String) {
        reset()
        self.peer = peer
        phase = .waiting
    }

    func setForeground(_ value: Bool) {
        foreground = value
        if value, deferredGrant, let token = permission {
            resolve(token, granted: true)
        } else if !value && [.requesting, .dialing, .answering, .active].contains(phase) {
            notice = "Call ended because Voice Lab left the foreground."
            end()
        }
    }

    func call() {
        guard phase == .ready else { return }
        ask(.askingCall)
    }

    func answer() {
        guard phase == .ringing else { return }
        ask(.askingAnswer)
    }

    private func ask(_ next: Phase) {
        guard foreground, session != nil else { return }
        phase = next
        notice = nil
        let token = UUID()
        permission = token
        audio.request { [weak self] granted in self?.resolve(token, granted: granted) }
    }

    private func resolve(_ token: UUID, granted: Bool) {
        guard token == permission, let session,
              phase == .askingCall || phase == .askingAnswer else { return }
        if granted && !foreground {
            deferredGrant = true
            return
        }
        permission = nil
        deferredGrant = false
        guard granted, audio.permitted else {
            notice = "Microphone access is off. Check Settings to call, or keep chatting."
            if phase == .askingAnswer { end() } else { phase = .ready }
            return
        }
        let answering = phase == .askingAnswer
        phase = answering ? .answering : .requesting
        control(Command(type: answering ? "voice_accept" : "voice_call", session: session, call: callID))
    }

    // A missing control acknowledgement must never leave a hot microphone.
    private func control(_ command: Command) {
        deadline?.cancel()
        deadline = Task { [weak self, ackTimeout] in
            do { try await Task.sleep(for: ackTimeout) } catch { return }
            guard !Task.isCancelled, let self else { return }
            self.reset()
            self.fault()
        }
        submit(command)
    }

    func end() {
        guard let session, ![.ready, .unavailable, .waiting, .ending].contains(phase) else { return }
        if phase == .askingCall {
            closeMedia()
            phase = .ready
            return
        }
        if phase == .requesting {
            // Cancel before the helper assigns an ID. Keep the acknowledgement deadline.
            phase = .ending
            return
        }
        closeMedia()
        guard let callID else { return }
        phase = .ending
        control(Command(type: "voice_end", session: session, call: callID))
    }

    func toggleMute() {
        guard phase == .active, !mutePending, let session, let callID else { return }
        wire.current?.suppress(true)
        mutePending = true
        control(Command(type: "voice_mute", session: session, call: callID, muted: !muted))
    }

    func checkAudio(now: ContinuousClock.Instant = .now) {
        guard foreground, phase == .active, let stream = wire.current else { return }
        switch stream.pulse(now: now) {
        case .closed: return
        case .stalled:
            notice = "Call ended because Voice Lab stopped responding."
            end()
        case .receiving:
            if noIncomingAudio { noIncomingAudio = false }
        case .missing:
            // Incoming audio can stop for a perfectly healthy, muted peer.
            if !noIncomingAudio { noIncomingAudio = true }
        }
    }

    private func watch(_ stream: VoiceStream) {
        monitor = Task { [weak self, weak stream] in
            while !Task.isCancelled {
                do { try await Task.sleep(for: .milliseconds(250)) } catch { return }
                guard let self, let stream, self.wire.current === stream else { return }
                self.checkAudio()
            }
        }
    }

    func receive(_ event: Event) {
        guard event.type == "voice", let peer, event.peer == peer,
              let handle = event.session, handle.utf8.count == 16,
              handle.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }),
              session == nil || session == handle, let number = event.call,
              (0...2_147_483_647).contains(number), let muted = event.muted else { return }
        switch event.state {
        case "ready":
            guard number == 0, phase == .waiting else { return }
            session = handle
            phase = .ready
        case "unavailable":
            guard number == 0 else { return }
            closeMedia()
            session = handle
            callID = nil
            phase = .unavailable
            notice = "Voice unavailable. Chat is still connected."
        case "ringing":
            let cancelled = phase == .ending && callID == nil
            guard number > lastCall[number & 1], cancelled ||
                  [.ready, .askingCall, .requesting].contains(phase) else { return }
            lastCall[number & 1] = number
            closeMedia()
            notice = nil
            callID = number
            phase = .ringing
            if cancelled { end() }
        case "dialing":
            guard session == handle, callID == nil, number > lastCall[number & 1],
                  [.requesting, .ending, .ready, .askingCall].contains(phase) else { return }
            lastCall[number & 1] = number
            deadline?.cancel()
            // A queued ring, end and ready can consume the local request
            // before the core's dialing arrives. Never adopt that orphan.
            let cancelled = phase != .requesting || !foreground
            callID = number
            phase = .dialing
            if cancelled { end() }
        case "active":
            guard number > 0, callID == number, foreground else { return }
            if phase == .active {
                // A repeated active event is not permission to unmute.
                guard mutePending, self.muted != muted else { return }
                mutePending = false
                deadline?.cancel()
                self.muted = muted
                wire.current?.suppress(muted)
                return
            }
            guard phase == .dialing || phase == .answering else { end(); return }
            guard audio.permitted else {
                notice = "Microphone access is off. Check Settings to call, or keep chatting."
                end()
                return
            }
            deadline?.cancel()
            phase = .active
            self.muted = muted
            let stream = VoiceStream(session: handle, call: number, peer: peer)
            stream.suppress(muted)
            wire.replace(stream)
            watch(stream)
            audio.start(stream) { [weak self, weak stream] in
                guard let self, let stream, self.wire.current === stream else { return }
                self.notice = "Audio stopped. Check your headset and microphone."
                self.end()
            }
        case "ended":
            guard number > 0, callID == number else { return }
            closeMedia()
            if event.reason == "crossed" { notice = "Both people called. Let one person try again." }
            if event.reason == "timeout" { notice = "Call timed out." }
            callID = nil
            phase = .waiting
        default:
            break
        }
    }
}
#endif
