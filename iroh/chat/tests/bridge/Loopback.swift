// SPDX-License-Identifier: GPL-2.0-only
// One endpoint per process. The test driver owns all bridge calls on this thread.
import Darwin
import Foundation

private struct Failed: Error {}
private func check(_ condition: Bool) throws {
    if !condition { throw Failed() }
}

private protocol Peer {
    func submit(_ command: Command) throws
    func poll() throws -> Event?
}

private struct SwiftPeer: Peer {
    func submit(_ command: Command) throws { try check(Bridge.submit(command)) }
    func poll() throws -> Event? { Bridge.poll() }
}

private final class JavaPeer: Peer {
    let process = Process()
    private let input = Pipe()
    private let output = Pipe()

    init(java: String, work: String) throws {
        process.executableURL = URL(fileURLWithPath: java)
        process.arguments = [
            "--enable-native-access=ALL-UNNAMED", "-Xcheck:jni", "-XX:-UsePerfData",
            "-Djava.io.tmpdir=" + work, "-Djava.library.path=" + work,
            "-cp", work, "org.manjaro.mobile.chat.JavaPeer",
        ]
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        try process.run()
    }

    // Only one outstanding request. The child returns a single UTF-8 line.
    private func call(_ op: String, _ data: Data = Data()) throws -> Data {
        let request = Data(op.utf8) + data + Data([10])
        try input.fileHandleForWriting.write(contentsOf: request)
        let fd = output.fileHandleForReading.fileDescriptor
        var answer = Data()
        var buffer = [UInt8](repeating: 0, count: 8192)
        while answer.last != 10 {
            var slot = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
            guard Darwin.poll(&slot, 1, 5000) == 1 else { throw Failed() }
            let count = Darwin.read(fd, &buffer, buffer.count)
            guard count > 0, answer.count + count <= 32769 else { throw Failed() }
            answer.append(contentsOf: buffer.prefix(count))
        }
        answer.removeLast()
        return answer
    }

    func submit(_ command: Command) throws {
        let op = command.type == "start" ? "start " : "command "
        try check(call(op, JSONEncoder().encode(command)) == Data("ok".utf8))
    }
    func poll() throws -> Event? {
        let reply = try call("poll")
        if reply == Data("empty".utf8) { return nil }
        return try JSONDecoder().decode(Event.self, from: reply)
    }
    func checkBounds() throws { try check(call("bounds") == Data("ok".utf8)) }
    func stop() throws {
        try check(call("stop") == Data("ok".utf8))
        process.waitUntilExit()
        try check(process.terminationStatus == 0)
    }
    func close() {
        try? input.fileHandleForWriting.close()
        if process.isRunning { process.terminate() }
        process.waitUntilExit()
    }
}

// Compare the entire advertised destination before dialing either test peer.
private func destination(_ ready: Event, _ profile: Profile) throws -> (id: String, invite: String) {
    let prefix = profile == .relay ? "mmr1." : "mm1."
    guard let id = ready.id, Session.validID(id),
          let invite = ready.invite, profile.acceptsInvite(invite), invite.hasPrefix(prefix),
          let address = profile.endpoint(ready) else { throw Failed() }
    let encoded = invite.dropFirst(prefix.count).replacingOccurrences(of: "-", with: "+")
        .replacingOccurrences(of: "_", with: "/")
    let padded = encoded + String(repeating: "=", count: (4 - encoded.utf8.count % 4) % 4)
    guard let raw = Data(base64Encoded: padded), raw.base64EncodedString() == padded,
          raw.prefix(32).map({ String(format: "%02x", $0) }).joined() == id else { throw Failed() }
    switch profile {
    case .direct:
        try check(invite.utf8.count == 76 && raw.count == 54 && raw[32..<36].elementsEqual([127, 0, 0, 1]))
        let port = Int(raw[36]) * 256 + Int(raw[37])
        try check(port > 0 && address == "127.0.0.1:\(port)")
    case .relay:
        // A relay invite contains the ID, a 16-byte token and exactly one URL.
        try check(address.wholeMatch(of: /[a-z0-9-]+\.relay\.n0\.iroh\.link/) != nil)
        try check(raw.dropFirst(48).elementsEqual("https://\(address)./".utf8))
    }
    return (id, invite)
}

private func checkKey(in dir: String, _ profile: Profile) throws {
    let (key, other) = profile == .relay ? ("relay-identity", "identity") : ("identity", "relay-identity")
    var info = stat()
    try check(lstat(dir + "/" + key, &info) == 0 && info.st_uid == getuid() &&
              info.st_mode == S_IFREG | 0o600 && info.st_nlink == 1 && info.st_size == 32)
    try check(lstat(dir + "/" + other, &info) == -1 && errno == ENOENT)
}

private extension Peer {
    @discardableResult func expect(_ type: String, peer: String? = nil, seconds: Int = 10) throws -> Event {
        let end = ContinuousClock.now + .seconds(seconds)
        while ContinuousClock.now < end {
            if let event = try poll() {
                try check(event.type == type && (peer == nil || peer == event.peer))
                return event
            }
            Thread.sleep(forTimeInterval: 0.03)
        }
        throw Failed()
    }

    func start(in work: URL, profile: Profile) throws -> (id: String, invite: String) {
        let directory = work.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false,
                                                attributes: [.posixPermissions: 0o700])
        let command = try Command.start(profile, in: directory, host: profile == .direct ? "127.0.0.1" : nil)
        guard let path = command.dir, URL(fileURLWithPath: path).deletingLastPathComponent().path == directory.path
            else { throw Failed() }
        switch profile {
        case .direct:
            try check(command.profile == nil && command.bind == "127.0.0.1" && command.port == 0)
        case .relay:
            try check(command.profile == "relay" && command.bind == nil && command.port == nil)
        }
        try submit(command)
        let ready = try expect("ready", seconds: profile == .relay ? 15 : 10)
        try checkKey(in: path, profile)
        return try destination(ready, profile)
    }
}

private struct Endpoint {
    let bridge: any Peer
    let id: String
    let invite: String

    init(_ bridge: any Peer, in work: URL, profile: Profile) throws {
        self.bridge = bridge
        (id, invite) = try bridge.start(in: work, profile: profile)
    }

    func reject(_ ticket: String, code: String) throws {
        try bridge.submit(Command(type: "connect", invite: ticket))
        try check(bridge.expect("error").code == code)
    }

    func request(_ remote: Endpoint, accept: Bool) throws {
        try bridge.submit(Command(type: "connect", invite: remote.invite))
        try bridge.expect("connecting", peer: remote.id)
        try remote.bridge.expect("incoming", peer: id)
        // Matching the wrong peer or attempting to send cannot grant consent.
        try remote.bridge.submit(Command(type: "accept", peer: remote.id))
        try check(remote.bridge.expect("error").code == "wrong_peer")
        try bridge.submit(Command(type: "send", tag: 1, text: "pending"))
        try check(bridge.expect("error").code == "not_connected")
        try remote.bridge.submit(Command(type: accept ? "accept" : "decline", peer: id))
        if accept {
            try remote.bridge.expect("connected", peer: id)
            try bridge.expect("connected", peer: remote.id)
        } else {
            try check(remote.bridge.expect("disconnected").reason == "declined")
            try check(bridge.expect("disconnected").reason == "declined")
        }
    }

    func send(_ text: String, tag: Int, to remote: Endpoint) throws {
        try bridge.submit(Command(type: "send", tag: tag, text: text))
        try check(bridge.expect("delivered").tag == tag)
        let incoming = try remote.bridge.expect("message", peer: id)
        // Compare exact UTF-8, including combining marks, rather than normalized strings.
        try check(incoming.tag == tag && incoming.text?.utf8.elementsEqual(text.utf8) == true)
    }

    func end(_ remote: Endpoint) throws {
        try bridge.submit(Command(type: "disconnect"))
        try check(bridge.expect("disconnected").reason == "ended")
        try check(remote.bridge.expect("disconnected").reason == "ended")
    }
}

@main private enum Loopback {
    static func run() throws {
        guard CommandLine.arguments.count >= 2,
              let tmp = ProcessInfo.processInfo.environment["TMPDIR"] else { throw Failed() }
        let profile: Profile
        switch Array(CommandLine.arguments.dropFirst(2)) {
        case []: profile = .direct
        case ["--use-public-relays"]: profile = .relay
        default: throw Failed()
        }
        let work = URL(fileURLWithPath: tmp, isDirectory: true)
        let child = try JavaPeer(java: CommandLine.arguments[1], work: tmp)
        defer { child.close() }
        defer { Bridge.stop() }
        let swift = try Endpoint(SwiftPeer(), in: work, profile: profile)
        let java = try Endpoint(child, in: work, profile: profile)
        try check(swift.id != java.id)
        try child.checkBounds()
        if profile == .relay {
            try swift.reject(swift.invite, code: "self_peer")
            try java.reject("mm1." + String(repeating: "A", count: 72), code: "invalid_invite")
        }
        try swift.request(java, accept: false)
        try swift.request(java, accept: true)
        try swift.send("សួស្តី 🌿\n\te\u{301}", tag: 1, to: java)
        try java.send("តបវិញ 🥭\n\"backslash\" \\ 👋🏽", tag: 1, to: swift)
        try java.end(swift)
        try java.request(swift, accept: true)
        let maximum = String(repeating: "🌏", count: 1024)
        try java.send(maximum, tag: 2, to: swift)
        try swift.send(maximum, tag: 2, to: java)
        try swift.end(java)
        try child.stop()
    }

    static func main() {
        signal(SIGPIPE, SIG_IGN)
        do { try run() } catch { exit(1) }
    }
}
