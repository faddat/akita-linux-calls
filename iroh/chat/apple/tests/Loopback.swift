// SPDX-License-Identifier: GPL-2.0-only
// Two processes because the Rust C ABI intentionally owns a single endpoint.
// Only the build script runs this fixture, with a fresh private TMPDIR.
import Foundation
import Darwin

private enum Failure: Error { case fixture }

private func require(_ condition: Bool) throws {
    if !condition { throw Failure.fixture }
}

private func submit(_ command: Command?) throws {
    guard let command, Bridge.submit(command) else { throw Failure.fixture }
}

@discardableResult
private func receive(_ type: String, _ state: inout Session) throws -> Event {
    let deadline = ContinuousClock.now + .seconds(12)
    while ContinuousClock.now < deadline {
        if let event = Bridge.poll() {
            try require(event.type == type && state.consume(event) == nil)
            return event
        }
        Thread.sleep(forTimeInterval: 0.05)
    }
    throw Failure.fixture
}

private func endpoint(_ dial: Bool) throws {
    guard let tmp = ProcessInfo.processInfo.environment["TMPDIR"] else { throw Failure.fixture }
    let fm = FileManager.default
    let root = URL(fileURLWithPath: tmp, isDirectory: true).appendingPathComponent(UUID().uuidString)
    try fm.createDirectory(at: root, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
    defer { try? fm.removeItem(at: root) }
    let identity = try privateDirectory(in: root)
    var state = Session()
    state.phase = .starting
    try submit(Command(type: "start", dir: identity.path, bind: "127.0.0.1", port: 0))
    defer { Bridge.stop() }
    try receive("ready", &state)
    try require(state.address.hasPrefix("127.0.0.1:"))
    if dial {
        var input = stat(), output = stat()
        try require(fstat(0, &input) == 0 && fstat(1, &output) == 0 &&
                    input.st_mode & S_IFMT == S_IFIFO && output.st_mode & S_IFMT == S_IFIFO)
        guard let remote = readLine(), let invite = readLine(), Session.validID(remote) else {
            throw Failure.fixture
        }
        try FileHandle.standardOutput.write(contentsOf: Data(state.myID.utf8))
        try FileHandle.standardOutput.close()
        for attempt in 0...1 {
            state.pendingInvite = invite
            try submit(state.connect())
            try receive("connecting", &state)
            try require(state.peer == remote)
            if attempt == 0 {
                let result = try receive("disconnected", &state)
                try require(result.reason == "declined")
                Thread.sleep(forTimeInterval: 0.5)
            }
        }
        try receive("connected", &state)
        state.draft = "Synthetic 🌿\r\nrequest"
        try submit(state.send())
        try receive("delivered", &state)
        try require(state.messages.last?.delivery == .delivered)
        let reply = try receive("message", &state)
        try require(reply.text == "Synthetic\tresponse")
        try receive("disconnected", &state)
    } else {
        let child = Process()
        let toChild = Pipe()
        let toParent = Pipe()
        child.standardInput = toChild
        child.standardOutput = toParent
        child.standardError = FileHandle.nullDevice
        child.executableURL = URL(fileURLWithPath: CommandLine.arguments[0])
        child.arguments = ["dial"]
        try child.run()
        defer {
            if child.isRunning { child.terminate() }
            child.waitUntilExit()
        }
        let payload = state.myID + "\n" + state.invite + "\n"
        try toChild.fileHandleForWriting.write(contentsOf: Data(payload.utf8))
        try toChild.fileHandleForWriting.close()
        let remote = String(decoding: try toParent.fileHandleForReading.readToEnd() ?? Data(), as: UTF8.self)
        try require(Session.validID(remote))
        for attempt in 0...1 {
            try receive("incoming", &state)
            try require(remote == state.peer)
            try submit(state.answer(attempt == 1, expected: remote))
            if attempt == 0 { try receive("disconnected", &state) }
        }
        try receive("connected", &state)
        let request = try receive("message", &state)
        try require(request.text == "Synthetic 🌿\nrequest")
        state.draft = "Synthetic\tresponse"
        try submit(state.send())
        try receive("delivered", &state)
        try require(state.messages.last?.delivery == .delivered)
        try submit(state.disconnect())
        try receive("disconnected", &state)
        child.waitUntilExit()
        try require(child.terminationStatus == 0)
    }
    try require(state.phase == .listening && state.messages.isEmpty)
}

@main enum Loopback {
    static func main() {
        signal(SIGPIPE, SIG_IGN)
        let dial = CommandLine.arguments.count == 2
        do {
            try endpoint(dial)
            if !dial { print("Swift FFI loopback passed: decline, reconnect, two-way delivery and disconnect.") }
        } catch {
            if !dial { print("Swift FFI loopback failed.") }
            exit(1)
        }
    }
}
