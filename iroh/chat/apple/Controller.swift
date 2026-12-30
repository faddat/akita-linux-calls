// SPDX-License-Identifier: GPL-2.0-only
import SwiftUI

@MainActor
final class Controller: ObservableObject {
    @Published var state = Session()
    @Published var interfaces = [Interface.loopback]
    @Published var selected = Interface.loopback
    private let worker = DispatchQueue(label: "org.manjaro.mobilechat.core", qos: .userInitiated)
    private var timer: DispatchSourceTimer?
    private var generation = 0

    func refresh() {
        guard state.phase == .offline else { return }
        let firstLoad = interfaces == [.loopback]
        interfaces = Interface.choices()
        if firstLoad || !interfaces.contains(selected) { selected = interfaces[0] }
    }

    func start() {
        guard state.phase == .offline else { return }
        guard Interface.choices().contains(selected) else {
            refresh()
            state.notice = "Address changed. Choose an available interface."
            return
        }
        let host = selected.host
        state = Session()
        state.phase = .starting
        generation += 1
        let current = generation
        worker.async {
            do {
                let base = try FileManager.default.url(for: .applicationSupportDirectory,
                              in: .userDomainMask, appropriateFor: nil, create: true)
                let dir = try privateDirectory(in: base)
                guard Bridge.submit(Command(type: "start", dir: dir.path, bind: host, port: 0)) else {
                    throw LocalError.unavailable
                }
            } catch {
                Task { @MainActor in self.fail(current, "Could not start sharing. Check private storage and address.") }
            }
        }
        let timer = DispatchSource.makeTimerSource(queue: worker)
        self.timer = timer
        timer.schedule(deadline: .now(), repeating: .milliseconds(100))
        timer.setEventHandler { [weak self] in
            var batch: [Event] = []
            while batch.count < 64, let event = Bridge.poll() { batch.append(event) }
            guard !batch.isEmpty else { return }
            DispatchQueue.main.async { [weak self, batch] in
                guard let self, self.generation == current else { return }
                for event in batch {
                    if let problem = self.state.consume(event) {
                        self.stop(problem)
                        break
                    }
                }
            }
        }
        timer.resume()
    }

    private func fail(_ current: Int, _ message: String) {
        if generation == current { stop(message) }
    }

    private func submit(_ command: Command?) {
        guard let command else { return }
        let current = generation
        worker.async {
            if !Bridge.submit(command) {
                Task { @MainActor in self.fail(current, "The endpoint could not process this request.") }
            }
        }
    }

    func connect() { submit(state.connect()) }
    func answer(_ accept: Bool, expected: String) { submit(state.answer(accept, expected: expected)) }
    func send() { submit(state.send()) }
    func disconnect() { submit(state.disconnect()) }

    #if os(macOS)
    func afterShutdown(_ completion: @escaping @MainActor @Sendable () -> Void) {
        worker.async { DispatchQueue.main.async(execute: completion) }
    }
    #endif

    func stop(_ message: String? = nil) {
        guard state.phase != .offline, state.phase != .stopping else { return }
        timer?.cancel()
        timer = nil
        generation += 1
        state = Session()
        state.phase = .stopping
        worker.async {
            Bridge.stop()
            DispatchQueue.main.async {
                self.state.phase = .offline
                self.state.notice = message
            }
        }
    }
}
