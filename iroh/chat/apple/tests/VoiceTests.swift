// SPDX-License-Identifier: GPL-2.0-only
// No endpoint, prompt, audio device, app window or real identity.
import Foundation
import os

@MainActor private final class Fixture {
    let audio = FakeVoiceDevice()
    let wire = VoiceWire()
    let session = "0123456789abcdef"
    let peer = String(repeating: "a", count: 64)
    var commands: [Command] = []
    var failures = 0
    lazy var voice = VoiceCall(audio: audio, wire: wire, submit: { [weak self] in
        self?.commands.append($0)
    }, fault: { [weak self] in self?.failures += 1 }, ackTimeout: .milliseconds(50))

    init() {
        audio.automatic = false
        voice.connected(to: peer)
    }

    func event(_ state: String, _ call: Int = 0, muted: Bool = false) -> Event {
        Event(type: "voice", peer: peer, state: state, session: session, call: call, muted: muted)
    }

    func receive(_ state: String, _ call: Int = 0, muted: Bool = false) {
        let value = event(state, call, muted: muted)
        precondition(!wire.poll(value))
        voice.receive(value)
    }

    func expect(_ type: String, _ call: Int? = nil, muted: Bool? = nil) {
        let last = commands.removeFirst()
        precondition(last.type == type && last.call == call && last.muted == muted && last.session == session)
        precondition(last.data == nil && last.text == nil && commands.isEmpty)
    }

    func dial(_ n: Int) {
        receive("ready")
        voice.call()
        expect("voice_call")
        receive("dialing", n)
        precondition(!audio.active && voice.phase == .dialing)
        receive("active", n)
        precondition(audio.active && voice.phase == .active)
    }
}

@main @MainActor enum VoiceTests {
    static func main() async throws {
        try profiles()
        relayConsent()
        for peerMode in [false, true] {
            internetEvents(peerMode: peerMode, optIn: false)
            internetEvents(peerMode: peerMode, optIn: true)
        }
        staleControls()
        unclaimedDialing()
        permission()
        lifecycle()
        frames()
        health()
        let f = Fixture()
        f.dial(1)
        f.voice.toggleMute()
        let limit = ContinuousClock.now + .seconds(2)
        while f.failures == 0, ContinuousClock.now < limit {
            try await Task.sleep(for: .milliseconds(20))
        }
        precondition(f.failures == 1 && !f.audio.active && f.wire.current == nil && f.voice.phase == .unavailable)
        print("Voice Lab checks passed with stub C bridge, simulated permission and synthetic PCM.")
    }

    private static func profiles() throws {
        let base = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: base, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: base) }
        let direct = try Command.start(.direct, in: base, host: "127.0.0.1")
        let relay = try Command.start(.relay, in: base)
        let encoded = try JSONEncoder().encode(direct)
        let object = try JSONSerialization.jsonObject(with: encoded) as! [String: Any]
        precondition(Set(object.keys) == ["type", "dir", "bind", "port", "voice"])
        precondition(object["voice"] as? Bool == true && direct.bind == "127.0.0.1" && direct.port == 0)
        precondition(direct.dir?.hasSuffix("/ManjaroMobileChatVoice") == true)
        precondition((try? Command.start(.direct, in: base, host: "127.0.0.1", relayVoice: true)) == nil)
        precondition(relay.dir?.hasSuffix("/ManjaroMobileChatVoiceRelay") == true)
        for (profile, name) in [(Profile.relay, "relay"), (Profile.peer, "peer")] {
            precondition((try? Command.start(profile, in: base, host: "127.0.0.1", relayVoice: true)) == nil)
            let standard = try Command.start(profile, in: base)
            let off = try Command.start(profile, in: base, relayVoice: false)
            for text in [standard, off] {
                precondition(tryKeys(text) == ["type", "profile", "dir"])
                precondition(text.type == "start" && text.profile == name && text.dir == relay.dir)
            }
            let on = try Command.start(profile, in: base, relayVoice: true)
            precondition(tryKeys(on) == ["type", "profile", "dir", "relay_voice"])
            precondition(on.type == "start" && on.profile == name && on.dir == relay.dir)
            precondition(on.relay_voice == true && on.voice == nil)
        }
        let audio = FakeVoiceDevice()
        let model = Controller(audio: audio)
        model.voice.connected(to: "offline")
        model.stop()
        precondition(model.voice.phase == .unavailable && audio.requests == 0)
    }

    private static func tryKeys(_ command: Command) -> Set<String> {
        let value = try! JSONSerialization.jsonObject(with: JSONEncoder().encode(command)) as! [String: Any]
        return Set(value.keys)
    }

    private static func relayConsent() {
        let audio = FakeVoiceDevice()
        let model = Controller(audio: audio)
        model.state.setRelayVoice(true)
        precondition(model.state.voiceEnabled && !model.state.relayVoice)
        model.select(.relay)
        precondition(!model.state.voiceEnabled && !model.state.relayVoice)
        model.state.setTryDirect(true)
        precondition(model.state.profile == .peer && !model.state.voiceEnabled)
        model.state.setRelayVoice(true)
        precondition(model.state.voiceEnabled && model.state.relayVoice)
        model.state.setTryDirect(false)
        precondition(model.state.profile == .relay && model.state.relayVoice)
        model.state.setRelayVoice(false)
        precondition(!model.state.voiceEnabled && !model.state.relayVoice)
        model.state.setRelayVoice(true)
        model.state.setTryDirect(true)
        precondition(model.state.profile == .peer && model.state.relayVoice)
        // Switch the session directly so this test never enumerates host interfaces.
        model.state.profile = .direct
        precondition(model.state.voiceEnabled && !model.state.relayVoice)
        model.select(.relay)
        precondition(model.state.profile == .relay && !model.state.voiceEnabled)
        model.state.setTryDirect(true)
        model.state.setRelayVoice(true)
        model.stop()
        precondition(model.state.profile == .relay && !model.state.voiceEnabled)
        precondition(!model.state.relayVoice && audio.requests == 0 && audio.opens == 0)
    }

    private static func internetEvents(peerMode: Bool, optIn: Bool) {
        let f = Fixture()
        let model = Controller(audio: f.audio)
        // Route events through the controller with an in-memory command sink.
        // No start(), interface lookup, system permission request or C submission.
        model.voice = f.voice
        f.voice.reset()
        model.select(.relay)
        model.state.setTryDirect(peerMode)
        if optIn { model.state.setRelayVoice(true) }
        model.state.phase = .starting
        model.state.setTryDirect(!peerMode)
        model.state.setRelayVoice(!optIn)
        precondition(model.state.voiceEnabled == optIn)
        let ready = Event(type: "ready", id: String(repeating: "b", count: 64),
                          profile: peerMode ? "peer" : "relay", relay: "node.example.invalid",
                          invite: peerMode ? "mmp1.fixture" : "mmr1.fixture")
        precondition(model.consume(ready) == nil && model.state.phase == .listening)
        precondition(model.consume(f.event("ready")) == nil && f.voice.phase == .unavailable)

        @MainActor func acceptPeer() {
            precondition(model.consume(Event(type: "incoming", peer: f.peer)) == nil)
            precondition(model.state.answer(true, expected: f.peer)?.type == "accept")
            precondition(model.consume(Event(type: "connected", peer: f.peer)) == nil)
            precondition(model.state.phase == .connected)
            precondition(f.voice.phase == (optIn ? .waiting : .unavailable))
            precondition(model.state.route == (peerMode ? .checking : nil))
            precondition(model.consume(Event(type: "path", peer: f.peer, route: "direct")) == nil)
            precondition(model.state.route == (peerMode ? .direct : nil))
            model.state.setRelayVoice(!optIn)
            precondition(model.state.relayVoice == optIn && f.audio.requests == 0)
        }

        @MainActor func exchangeText() {
            model.state.draft = "hello"
            guard let sent = model.state.send(), let tag = sent.tag else { preconditionFailure() }
            precondition(sent.text == "hello" && tryKeys(sent) == ["type", "text", "tag"])
            precondition(model.consume(Event(type: "delivered", tag: tag)) == nil)
            precondition(model.state.messages.last?.delivery == .delivered)
            precondition(model.consume(Event(type: "message", peer: f.peer, tag: 1, text: "reply")) == nil)
            precondition(model.state.phase == .connected && model.state.messages.last?.text == "reply")
        }

        // Legacy peers can still chat. A disconnect ends the call capability
        // for this peer while the original share continues listening.
        acceptPeer()
        precondition(model.consume(f.event("unavailable")) == nil)
        f.voice.call()
        precondition(f.voice.phase == .unavailable && f.audio.requests == 0)
        exchangeText()
        let ended = Event(type: "disconnected", reason: "ended")
        precondition(model.consume(ended) == nil && model.state.phase == .listening)
        precondition(model.state.route == nil && (model.state.profile == .peer) == peerMode)
        precondition(model.state.relayVoice == optIn && model.state.messages.isEmpty)
        acceptPeer()
        precondition(model.consume(f.event("ready")) == nil)
        precondition(f.voice.phase == (optIn ? .ready : .unavailable))
        f.audio.permitted = false
        f.voice.call()
        precondition(f.audio.requests == (optIn ? 1 : 0) && f.commands.isEmpty)
        if optIn { precondition(f.voice.phase == .ready && f.voice.notice != nil) }
        precondition(model.consume(f.event("ringing", 2)) == nil)
        f.voice.answer()
        if optIn {
            f.expect("voice_end", 2)
            precondition(f.voice.notice != nil && f.audio.requests == 2)
        } else {
            precondition(f.voice.phase == .unavailable && f.audio.requests == 0)
        }
        precondition(f.audio.opens == 0 && f.commands.isEmpty)
        exchangeText()
        if optIn {
            precondition(model.consume(f.event("ended", 2)) == nil)
            precondition(model.consume(f.event("ready")) == nil)
            f.audio.permitted = true
            f.voice.call()
            f.expect("voice_call")
            precondition(model.consume(f.event("dialing", 3)) == nil && f.audio.opens == 0)
            precondition(model.consume(f.event("active", 3)) == nil && f.audio.active)
            let stream = f.audio.stream
            precondition(model.consume(Event(type: "path", peer: f.peer, route: "relay")) == nil)
            precondition(model.state.route == (peerMode ? .relay : nil))
            precondition(f.voice.phase == .active && f.audio.stream === stream && f.commands.isEmpty)
        }
        precondition(model.consume(ended) == nil && f.voice.phase == .unavailable)
        precondition(model.state.route == nil && !f.audio.active && f.audio.opens == f.audio.closes)
    }

    private static func staleControls() {
        let f = Fixture()
        f.receive("ready")
        let originalReady = f.voice.controls
        f.receive("ringing", 2)
        // Capture the same snapshot as the rendered buttons, before a tap arrives.
        let ring = f.voice.controls
        let answer = { f.voice.perform(.answer, for: ring) }
        let decline = { f.voice.perform(.end, for: ring) }
        f.receive("ended", 2)
        f.receive("ready")
        f.voice.perform(.call, for: originalReady)
        precondition(f.voice.phase == .ready && f.audio.requests == 0 && f.commands.isEmpty)
        f.receive("ringing", 4)
        answer()
        decline()
        precondition(f.voice.phase == .ringing && f.commands.isEmpty)
        precondition(f.audio.requests == 0 && f.audio.opens == 0)

        f.voice.perform(.answer, for: f.voice.controls)
        f.expect("voice_accept", 4)
        precondition(f.audio.requests == 1 && !f.audio.active)
        f.receive("active", 4)
        let previousCall = f.voice.controls
        f.receive("ended", 4)
        f.dial(1)
        f.voice.perform(.toggleMute, for: previousCall)
        f.voice.perform(.end, for: previousCall)
        precondition(f.voice.phase == .active && f.audio.active && f.commands.isEmpty)

        // Replaying Mute must never unmute, even after the acknowledgement.
        let unmuted = f.voice.controls
        f.voice.perform(.toggleMute, for: unmuted)
        f.expect("voice_mute", 1, muted: true)
        f.receive("active", 1, muted: true)
        f.voice.perform(.toggleMute, for: unmuted)
        precondition(f.voice.muted && !f.voice.mutePending && f.commands.isEmpty)
        f.voice.perform(.toggleMute, for: f.voice.controls)
        f.expect("voice_mute", 1, muted: false)
        f.receive("active", 1)
        f.voice.perform(.toggleMute, for: unmuted)
        precondition(!f.voice.muted && !f.voice.mutePending && f.commands.isEmpty)
        f.voice.perform(.end, for: f.voice.controls)
        f.expect("voice_end", 1)
        precondition(!f.audio.active)
        f.receive("ended", 1)

        // Reconnect with identical synthetic peer, session and call identifiers.
        f.voice.connected(to: f.peer)
        f.receive("ready")
        f.receive("ringing", 2)
        answer()
        decline()
        precondition(f.voice.phase == .ringing && f.audio.requests == 2 && f.commands.isEmpty)
        f.voice.reset()
    }

    private static func unclaimedDialing() {
        let f = Fixture()
        let model = Controller(audio: f.audio)
        model.voice = f.voice
        model.state.peer = f.peer
        model.state.phase = .connected

        // The worker polls an entire batch before the UI handles its controls.
        @MainActor func batch(_ events: Event...) {
            let controls = events.filter { !f.wire.poll($0) }
            for event in controls { precondition(model.consume(event) == nil) }
        }

        batch(f.event("ready"))
        f.voice.perform(.call, for: f.voice.controls)
        f.expect("voice_call")
        precondition(f.voice.phase == .requesting && f.audio.requests == 1)
        batch(f.event("ringing", 2), f.event("ended", 2), f.event("ready"), f.event("dialing", 1))
        f.expect("voice_end", 1)
        precondition(f.voice.phase == .ending && f.audio.opens == 0 && f.wire.current == nil)
        batch(f.event("active", 1))
        precondition(f.voice.phase == .ending && f.audio.opens == 0 && f.commands.isEmpty)
        batch(f.event("ended", 1), f.event("ready"))
        precondition(f.voice.phase == .ready && f.audio.requests == 1 && f.audio.opens == 0)

        var otherPeer = f.event("dialing", 3)
        otherPeer.peer = String(repeating: "b", count: 64)
        var otherSession = f.event("dialing", 3)
        otherSession.session = "1111111111111111"
        batch(otherPeer, otherSession)
        precondition(f.voice.phase == .ready && f.commands.isEmpty)

        // A fresh tap is still allowed to place the next call on this chat.
        f.voice.perform(.call, for: f.voice.controls)
        f.expect("voice_call")
        batch(f.event("dialing", 3), f.event("active", 3))
        precondition(f.voice.phase == .active && f.audio.active && f.audio.opens == 1)
        batch(f.event("dialing", 1))
        precondition(f.voice.phase == .active && f.audio.active && f.commands.isEmpty)
        f.voice.perform(.end, for: f.voice.controls)
        f.expect("voice_end", 3)
        batch(f.event("ended", 3), f.event("ready"))
        precondition(f.voice.phase == .ready && !f.audio.active && f.audio.closes == 1)
    }

    private static func permission() {
        let f = Fixture()
        f.voice.call()
        f.voice.answer()
        var event = f.event("ready")
        event.peer = "other"
        f.voice.receive(event)
        precondition(f.voice.phase == .waiting && f.audio.requests == 0)
        f.receive("ready")
        f.audio.autoGrant = false
        f.voice.call()
        f.voice.call()
        precondition(f.audio.requests == 1 && f.commands.isEmpty)
        f.receive("ringing", 2)
        f.audio.resolve(true)
        precondition(f.voice.phase == .ringing && f.commands.isEmpty)
        f.voice.answer()
        f.receive("ended", 2)
        f.receive("ready")
        f.receive("ringing", 4)
        f.audio.resolve(true)
        precondition(f.voice.phase == .ringing && f.commands.isEmpty && f.audio.opens == 0)
        f.voice.answer()
        f.audio.resolve(false)
        f.expect("voice_end", 4)
        precondition(f.voice.notice != nil)
        f.receive("ended", 4)
        f.receive("ready")
        f.voice.call()
        f.voice.end()
        f.audio.resolve(true)
        precondition(f.voice.phase == .ready && f.commands.isEmpty)
        f.voice.call()
        f.audio.resolve(false)
        precondition(f.voice.phase == .ready && f.voice.notice != nil)
        f.voice.call()
        f.voice.setForeground(false)
        f.audio.resolve(true)
        precondition(f.voice.phase == .askingCall && f.commands.isEmpty)
        f.voice.setForeground(true)
        f.expect("voice_call")
        f.voice.end()
        f.receive("ringing", 6)
        f.expect("voice_end", 6)
        f.receive("ended", 6)
        f.receive("ready")
        f.voice.call()
        f.voice.reset()
        f.audio.resolve(true)
        precondition(f.commands.isEmpty && f.audio.opens == 0 && f.voice.phase == .unavailable)
    }

    private static func lifecycle() {
        let f = Fixture()
        f.receive("ready")
        f.voice.call()
        f.expect("voice_call")
        f.receive("dialing", 1)
        f.receive("ended", 1) // Crossed requests.
        f.receive("ready")
        f.receive("active", 1)
        f.receive("ringing", 2)
        f.receive("active", 2) // Never implicitly answer.
        f.expect("voice_end", 2)
        f.receive("ended", 2)
        f.receive("ready")
        f.receive("ringing", 4)
        f.voice.answer()
        f.expect("voice_accept", 4)
        f.receive("active", 2)
        var stale = f.event("active", 4)
        stale.session = "1111111111111111"
        f.voice.receive(stale)
        precondition(f.audio.opens == 0)
        f.receive("active", 4)
        f.receive("active", 4)
        let old = f.wire.current!
        let interrupted = f.audio.failure!
        f.receive("ended", 1)
        precondition(f.audio.opens == 1 && f.audio.active && old.open)
        interrupted()
        f.expect("voice_end", 4)
        precondition(f.audio.closes == 1 && !old.open)
        f.receive("ended", 4)
        f.dial(3)
        interrupted()
        precondition(f.audio.active && f.voice.phase == .active)
        f.voice.setForeground(false)
        f.expect("voice_end", 3)
        precondition(!f.audio.active && f.audio.closes == 2)
        f.voice.setForeground(true)
        f.receive("ended", 3)
        f.dial(5)
        f.audio.permitted = false
        f.audio.tick()
        f.expect("voice_end", 5)
        precondition(!f.audio.active)
        f.audio.permitted = true
        f.receive("ended", 5)
        f.dial(7)
        f.receive("unavailable")
        precondition(!f.audio.active && f.voice.phase == .unavailable)
        f.voice.connected(to: f.peer)
        f.dial(1)
        let last = f.wire.current!
        let released = OSAllocatedUnfairLock(initialState: 0)
        last.onClose { released.withLock { $0 += 1 } }
        precondition(!f.wire.poll(Event(type: "disconnected")) && !last.open)
        precondition(released.withLock { $0 } == 1)
        f.voice.reset()
        precondition(released.withLock { $0 } == 1)
        precondition(f.audio.opens == f.audio.closes && f.wire.current == nil)
    }

    private static func health() {
        let f = Fixture()
        f.dial(1)
        let stream = f.wire.current!
        let start = ContinuousClock.now
        // Simulate a responsive main actor and a silent (possibly muted) peer.
        for second in 1...8 {
            f.voice.checkAudio(now: start + .seconds(second))
            precondition(f.voice.noIncomingAudio == (second >= 5))
        }
        precondition(f.voice.phase == .active && f.audio.active && f.commands.isEmpty)
        let recovery = start + .seconds(8)
        var event = Event(type: "voice_frame", session: f.session, call: 3,
                          data: FakeVoiceDevice.android.base64EncodedString(), seq: 5)
        stream.receive(event, now: recovery)
        f.voice.checkAudio(now: recovery)
        precondition(f.voice.noIncomingAudio) // A different call cannot clear the hint.
        event.call = 1
        stream.receive(event, now: recovery)
        f.voice.checkAudio(now: recovery)
        precondition(!f.voice.noIncomingAudio && f.audio.active)
        for second in 9...12 { f.voice.checkAudio(now: start + .seconds(second)) }
        stream.receive(event, now: recovery + .seconds(4)) // Duplicate packet.
        f.voice.checkAudio(now: recovery + .milliseconds(4999))
        precondition(!f.voice.noIncomingAudio)
        f.voice.checkAudio(now: recovery + .seconds(5))
        precondition(f.voice.noIncomingAudio && stream.open)
        f.voice.setForeground(false)
        f.expect("voice_end", 1)
        precondition(!f.voice.noIncomingAudio && !f.audio.active && !stream.open)

        f.voice.setForeground(true)
        f.receive("ended", 1)
        f.dial(3)
        let current = f.wire.current!
        let pulse = ContinuousClock.now
        f.voice.checkAudio(now: pulse)
        precondition(!f.voice.noIncomingAudio && current.responsive(now: pulse + .milliseconds(1999)))
        // No main-actor progress. Even new or recently buffered PCM must
        // stay behind the gate before the watchdog disposes the device.
        let late = pulse + .seconds(2)
        precondition(!current.responsive(now: late))
        current.capture(FakeVoiceDevice.apple, epoch: current.epoch, now: late - .milliseconds(1))
        current.capture(FakeVoiceDevice.apple, epoch: current.epoch, now: late)
        precondition(current.transmit(now: late) { _ in false })
        f.voice.checkAudio(now: late)
        f.expect("voice_end", 3)
        precondition(!f.audio.active && !current.open && f.voice.phase == .ending)

        // Local input and output must each progress, independently of the peer.
        var device = AudioHeartbeat(now: start)
        precondition(!device.stalled(now: start + .milliseconds(999)))
        device.output = start + .seconds(1)
        precondition(device.stalled(now: start + .seconds(1)))
        device.input = start + .seconds(1)
        precondition(!device.stalled(now: start + .seconds(1)))
        device.input = start + .seconds(2)
        precondition(device.stalled(now: start + .seconds(2)))
    }

    private static func frames() {
        let f = Fixture()
        f.dial(1)
        let stream = f.wire.current!
        let epoch = stream.epoch
        let bytes = FakeVoiceDevice.apple
        let expected = bytes.base64EncodedString()
        precondition(bytes.count == 640 && expected.utf8.count == 856)
        precondition(Array(bytes.prefix(4)) == [1, 255, 98, 255])
        let session = f.session
        let count = OSAllocatedUnfairLock(initialState: 0)
        let send: @Sendable (Command) -> Bool = { command in
            precondition(command.type == "voice_frame" && command.session == session && command.call == 1)
            precondition(command.data == expected)
            count.withLock { $0 += 1 }
            return true
        }
        let now = ContinuousClock.now
        stream.capture(bytes.prefix(20), epoch: epoch, now: now)
        stream.capture(bytes.suffix(620), epoch: epoch, now: now)
        precondition(stream.transmit(now: now, send) && count.withLock { $0 } == 1)
        for _ in 0..<5 { stream.capture(bytes, epoch: epoch, now: now) }
        for _ in 0..<5 { precondition(stream.transmit(now: now, send)) }
        precondition(count.withLock { $0 } == 4)
        stream.capture(bytes, epoch: epoch, now: now)
        precondition(stream.transmit(now: now + .milliseconds(100), send))
        stream.capture(bytes, epoch: epoch)
        f.voice.toggleMute()
        f.expect("voice_mute", 1, muted: true)
        precondition(stream.epoch == 0 && f.voice.mutePending)
        f.receive("active", 1)
        precondition(stream.epoch == 0 && f.voice.mutePending)
        f.receive("active", 1, muted: true)
        f.receive("active", 1)
        precondition(stream.epoch == 0 && f.voice.muted && !f.voice.mutePending)
        let incoming = FakeVoiceDevice.android.base64EncodedString()
        var packet = Event(type: "voice_frame", session: session, call: 1, data: incoming, seq: 1)
        precondition(f.wire.poll(packet) && f.wire.poll(packet))
        f.audio.tick()
        f.audio.tick()
        precondition(f.audio.sent == 0 && f.audio.matched == 1 && f.audio.mismatched == 0)
        f.voice.toggleMute()
        f.expect("voice_mute", 1, muted: false)
        precondition(stream.epoch == 0 && f.voice.mutePending)
        f.receive("active", 1)
        precondition(stream.epoch > epoch && !f.voice.muted && !f.voice.mutePending)
        stream.capture(bytes, epoch: epoch) // Stale hardware callback.
        precondition(stream.transmit(send) && count.withLock { $0 } == 4)
        f.audio.tick()
        precondition(stream.transmit(send) && count.withLock { $0 } == 5)
        packet.seq = 2
        packet.call = 3
        stream.receive(packet)
        packet.call = 1
        packet.data = "invalid"
        stream.receive(packet)
        precondition(stream.playback() == nil)
        packet.data = incoming
        stream.receive(packet, now: now)
        precondition(stream.playback(now: now + .milliseconds(100)) == nil)
        for n in 3...7 {
            packet.seq = UInt64(n)
            stream.receive(packet, now: now)
        }
        for _ in 0..<3 { precondition(stream.playback(now: now) == FakeVoiceDevice.android) }
        precondition(stream.playback(now: now) == nil)
        f.audio.tick()
        precondition(!stream.transmit { _ in false })
        f.audio.tick()
        let ended = f.event("ended", 1)
        precondition(!f.wire.poll(ended) && !stream.open)
        precondition(stream.transmit(send) && count.withLock { $0 } == 5)
        f.voice.receive(ended)
        precondition(f.audio.closes == 1 && !f.audio.active)
    }
}
