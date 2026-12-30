// SPDX-License-Identifier: GPL-2.0-only
import SwiftUI

@MainActor
final class Controller: ObservableObject {
    @Published var state = Session()
    @Published var interfaces = Interface.available([])
    @Published var selected: Interface? = Interface.offersLoopback ? .loopback : nil
    private let worker = DispatchQueue(label: "org.manjaro.mobilechat.core", qos: .userInitiated)
    private var timer: DispatchSourceTimer?
    private var generation = 0
    #if MM_VOICE
    private let audio: any VoiceDevice
    private let voiceWire = VoiceWire()
    lazy var voice = VoiceCall(audio: audio, wire: voiceWire, submit: { [weak self] command in
        guard let self, self.state.voiceEnabled, self.state.phase == .connected else { return }
        self.submit(command)
    }, fault: { [weak self] in
        self?.stop("Call control failed. Start sharing again.")
    })

    init(audio: any VoiceDevice = AppleVoiceDevice()) { self.audio = audio }

    private func updateVoicePolling() {
        // Keep normal chat cadence until a call starts ringing or dialing.
        let idle = [.waiting, .unavailable, .ready, .askingCall].contains(voice.phase)
        let interval = DispatchTimeInterval.milliseconds(idle ? 100 : 10)
        timer?.schedule(deadline: .now() + interval, repeating: interval)
    }
    #endif

    func select(_ profile: Profile) {
        guard state.phase == .offline else { return }
        state.profile = profile
        state.notice = nil
        if profile == .direct { refresh() }
    }

    func refresh() {
        guard state.phase == .offline, state.profile == .direct else { return }
        let firstLoad = interfaces == [.loopback]
        interfaces = Interface.choices()
        if firstLoad || !interfaces.contains(where: { $0 == selected }) { selected = interfaces.first }
    }

    func start() {
        guard state.phase == .offline else { return }
        let profile = state.profile
        let host: String?
        if profile == .direct {
            guard let selected, Interface.choices().contains(selected) else {
                refresh()
                state.notice = interfaces.isEmpty ? nil : "Address changed. Choose an available interface."
                return
            }
            host = selected.host
        } else {
            host = nil
        }
        state.notice = nil
        state.phase = .starting
        generation += 1
        let current = generation
        #if MM_VOICE
        // Freeze the wire policy on the same actor and at the same time as Start.
        let relayVoice = state.relayVoice
        let wire = state.voiceEnabled ? voiceWire : nil
        #endif
        worker.async {
            do {
                let base = try FileManager.default.url(for: .applicationSupportDirectory,
                              in: .userDomainMask, appropriateFor: nil, create: true)
                #if MM_VOICE
                let command = try Command.start(profile, in: base, host: host, relayVoice: relayVoice)
                #else
                let command = try Command.start(profile, in: base, host: host)
                #endif
                guard Bridge.submit(command) else {
                    if profile == .peer {
                        Task { @MainActor in self.fail(current, Session.peerUnavailable) }
                        return
                    }
                    #if MM_VOICE
                    if relayVoice {
                        Task { @MainActor in
                            self.fail(current, "Relay calls couldn’t start. Rebuild Voice Lab and its chat library from the same revision, or leave test calls off.")
                        }
                        return
                    }
                    #endif
                    throw LocalError.unavailable
                }
            } catch {
                Task { @MainActor in self.fail(current, "Could not start sharing. Check private storage and settings.") }
            }
        }
        let timer = DispatchSource.makeTimerSource(queue: worker)
        self.timer = timer
        timer.schedule(deadline: .now(), repeating: .milliseconds(100))
        // DispatchSource fires on worker. Explicit Sendable keeps this closure
        // from inheriting the controller's main-actor isolation in Swift 6.
        timer.setEventHandler { @Sendable [weak self] in
            var batch: [Event] = []
            for _ in 0..<64 {
                guard let event = Bridge.poll() else { break }
                #if MM_VOICE
                if let wire {
                    if wire.poll(event) { continue }
                } else if event.type == "voice" || event.type == "voice_frame" {
                    continue
                }
                #endif
                batch.append(event)
            }
            #if MM_VOICE
            if let stream = wire?.current, !stream.transmit(Bridge.submit) {
                stream.close()
                Task { @MainActor [weak self] in self?.fail(current, "Call transport failed. Start sharing again.") }
                return
            }
            #endif
            guard !batch.isEmpty else { return }
            DispatchQueue.main.async { [weak self, batch] in
                guard let self, self.generation == current else { return }
                for event in batch {
                    if let problem = self.consume(event) {
                        self.stop(problem)
                        break
                    }
                }
            }
        }
        timer.resume()
    }

    func consume(_ event: Event) -> String? {
        #if MM_VOICE
        if event.type == "voice" {
            if state.phase == .connected && state.voiceEnabled {
                voice.receive(event)
                updateVoicePolling()
            }
            return nil
        }
        #endif
        if let problem = state.consume(event) { return problem }
        #if MM_VOICE
        if event.type == "connected", state.phase == .connected, state.voiceEnabled {
            voice.connected(to: state.peer)
        } else if event.type == "disconnected" {
            voice.reset()
            updateVoicePolling()
        }
        #endif
        return nil
    }

    private func fail(_ current: Int, _ message: String) {
        if generation == current { stop(message) }
    }

    private func submit(_ command: Command?) {
        guard let command else { return }
        let current = generation
        worker.async {
            if !Bridge.submit(command) {
                #if MM_VOICE
                self.voiceWire.replace(nil)
                #endif
                Task { @MainActor in self.fail(current, "The endpoint could not process this request.") }
            }
        }
    }

    func connect() { submit(state.connect()) }
    func answer(_ accept: Bool, expected: String) { submit(state.answer(accept, expected: expected)) }
    func send() { submit(state.send()) }
    func disconnect() {
        #if MM_VOICE
        voice.reset()
        #endif
        submit(state.disconnect())
    }

    #if os(macOS)
    func afterShutdown(_ completion: @escaping @MainActor @Sendable () -> Void) {
        worker.async { DispatchQueue.main.async(execute: completion) }
    }
    #endif

    func stop(_ message: String? = nil) {
        #if MM_VOICE
        voice.reset()
        if state.phase == .offline && state.relayVoice { state.setRelayVoice(false) }
        #endif
        if state.phase == .offline && state.profile == .peer { state.setTryDirect(false) }
        guard state.phase != .offline, state.phase != .stopping else { return }
        timer?.cancel()
        timer = nil
        generation += 1
        let profile = state.profile
        state = Session()
        state.profile = profile.isInternet ? .relay : .direct
        state.phase = .stopping
        worker.async {
            Bridge.stop()
            DispatchQueue.main.async {
                self.state = Session()
                self.state.notice = message
            }
        }
    }
}
