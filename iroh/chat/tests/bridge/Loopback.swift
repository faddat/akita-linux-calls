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
    let prefix: String
    switch profile {
    case .direct: prefix = "mm1."
    case .relay: prefix = "mmr1."
    case .peer: prefix = "mmp1."
    }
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
    case .relay, .peer:
        // Both Internet profiles start with only an ID, a token and one relay URL.
        try check(ready.profile == (profile == .peer ? "peer" : "relay") && ready.addr == nil)
        try check(address.wholeMatch(of: /[a-z0-9-]+\.relay\.n0\.iroh\.link/) != nil)
        try check(raw.dropFirst(48).elementsEqual("https://\(address)./".utf8))
    }
    return (id, invite)
}

private func checkKey(in dir: String, _ profile: Profile) throws {
    let (key, other) = profile == .direct ? ("identity", "relay-identity") : ("relay-identity", "identity")
    var info = stat()
    try check(lstat(dir + "/" + key, &info) == 0 && info.st_uid == getuid() &&
              info.st_mode == S_IFREG | 0o600 && info.st_nlink == 1 && info.st_size == 32)
    try check(lstat(dir + "/" + other, &info) == -1 && errno == ENOENT)
}

private extension Peer {
    func nextEvent(seconds: Int = 10) throws -> Event {
        let end = ContinuousClock.now + .seconds(seconds)
        while ContinuousClock.now < end {
            if let event = try poll() { return event }
            Thread.sleep(forTimeInterval: 0.03)
        }
        throw Failed()
    }

    @discardableResult func expect(_ type: String, peer: String? = nil, seconds: Int = 10) throws -> Event {
        let event = try nextEvent(seconds: seconds)
        try check(event.type == type && (peer == nil || peer == event.peer))
        return event
    }

    func start(in work: URL, profile: Profile) throws -> (id: String, invite: String) {
        let directory = work.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false,
                                                attributes: [.posixPermissions: 0o700])
        let host = profile == .direct ? "127.0.0.1" : nil
        #if MM_VOICE
        let command = try Command.start(profile, in: directory, host: host, relayVoice: profile != .direct)
        switch profile {
        case .direct: try check(command.voice == true && command.relay_voice == nil)
        case .relay, .peer: try check(command.voice == nil && command.relay_voice == true)
        }
        #else
        let command = try Command.start(profile, in: directory, host: host)
        #endif
        guard let path = command.dir, URL(fileURLWithPath: path).deletingLastPathComponent().path == directory.path
            else { throw Failed() }
        switch profile {
        case .direct:
            try check(command.profile == nil && command.bind == "127.0.0.1" && command.port == 0)
        case .relay, .peer:
            try check(command.profile == (profile == .peer ? "peer" : "relay") &&
                      command.bind == nil && command.port == nil)
        }
        try submit(command)
        let ready = try expect("ready", seconds: profile == .direct ? 10 : 15)
        try checkKey(in: path, profile)
        return try destination(ready, profile)
    }
}

// Path notifications can interleave with any chat, call or frame event.
// Consume at most one notification per poll so callers retain their deadlines.
private final class ObservedPeer: Peer {
    private let transport: any Peer
    let profile: Profile
    private var connectedID: String?
    private var route: String?

    init(_ transport: any Peer, profile: Profile) {
        self.transport = transport
        self.profile = profile
    }

    func submit(_ command: Command) throws { try transport.submit(command) }

    func poll() throws -> Event? {
        guard let event = try transport.poll() else { return nil }
        if event.type == "path" {
            guard profile == .peer, let connectedID, event.peer == connectedID,
                  let path = event.route, ["checking", "direct", "relay"].contains(path),
                  path != route, event.addr == nil, event.relay == nil, event.invite == nil
                  else { throw Failed() }
            route = path
            return nil
        }
        try check(event.route == nil)
        if event.type == "connected" {
            guard connectedID == nil, let id = event.peer, Session.validID(id) else { throw Failed() }
            connectedID = id
        } else if event.type == "disconnected" {
            connectedID = nil
            route = nil
        }
        return event
    }

    func hasRoute(requireDirect: Bool) -> Bool {
        route == "direct" || (!requireDirect && route == "relay")
    }
}

private final class Endpoint {
    let bridge: ObservedPeer
    let id: String
    let invite: String
    #if MM_VOICE
    var session = ""
    #endif

    init(_ transport: any Peer, in work: URL, profile: Profile) throws {
        let bridge = ObservedPeer(transport, profile: profile)
        self.bridge = bridge
        (id, invite) = try bridge.start(in: work, profile: profile)
    }

    func reject(_ ticket: String, code: String) throws {
        try bridge.submit(Command(type: "connect", invite: ticket))
        try check(bridge.expect("error").code == code)
    }

    func request(_ remote: Endpoint, accept: Bool, requireDirect: Bool = false) throws {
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
            // Peer mode can spend another 30 seconds negotiating after consent.
            let timeout = bridge.profile == .peer ? 40 : 10
            try remote.bridge.expect("connected", peer: id, seconds: timeout)
            try bridge.expect("connected", peer: remote.id, seconds: timeout)
            #if MM_VOICE
            try control("ready", from: remote, call: 0, fresh: true)
            try remote.control("ready", from: self, call: 0, fresh: true)
            #endif
            if bridge.profile == .peer {
                // Both endpoints must have a concrete route in this connection.
                // A checking notification alone never counts as success.
                let until = ContinuousClock.now + .seconds(25)
                while !bridge.hasRoute(requireDirect: requireDirect) ||
                      !remote.bridge.hasRoute(requireDirect: requireDirect) {
                    try check(ContinuousClock.now < until)
                    try check(bridge.poll() == nil && remote.bridge.poll() == nil)
                    Thread.sleep(forTimeInterval: 0.03)
                }
            }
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
        #if MM_VOICE
        for (local, other) in [(self, remote), (remote, self)] {
            var event = try local.bridge.nextEvent()
            // Closing chat may close the idle voice stream first.
            if event.type == "voice" {
                try check(event.state == "unavailable" && event.call == 0 && event.muted == false &&
                          event.session == local.session && event.peer == other.id)
                event = try local.bridge.nextEvent()
            }
            try check(event.type == "disconnected" && event.reason == "ended")
        }
        #else
        try check(bridge.expect("disconnected").reason == "ended")
        try check(remote.bridge.expect("disconnected").reason == "ended")
        #endif
        if bridge.profile == .peer {
            try check(bridge.poll() == nil && remote.bridge.poll() == nil)
        }
    }
}

#if MM_VOICE
// Synthetic PCM only. A different triangle period in each direction prevents
// looped-back samples from passing. Vary the phase to identify individual frames.
private final class MediaProbe {
    let period: Int
    let profile: Profile
    var pending: [Data] = []
    var lastSequence: UInt64?
    var sent = 0
    var received = 0

    init(period: Int, profile: Profile) {
        self.period = period
        self.profile = profile
    }

    func payload() -> String {
        var bytes = Data(capacity: 640)
        for i in 0..<320 {
            let phase = (i + sent * 3) % period
            let sample = (abs(phase - period / 2) - period / 4) * (48_000 / period)
            bytes.append(UInt8(truncatingIfNeeded: sample))
            bytes.append(UInt8(truncatingIfNeeded: sample >> 8))
        }
        pending.append(bytes)
        sent += 1
        return bytes.base64EncodedString()
    }

    private func matches(_ pcm: Data, _ original: Data) -> Bool {
        if profile == .direct { return pcm == original }
        // Each relay block is independently compressed. Require at least
        // 20 dB signal-to-error ratio and detect accidental raw PCM passthrough.
        func sample(_ data: Data, _ offset: Int) -> Int {
            let word = UInt16(data[offset]) | (UInt16(data[offset + 1]) << 8)
            return Int(Int16(bitPattern: word))
        }
        var energy = 0, error = 0
        for i in stride(from: 0, to: 640, by: 2) {
            let expected = sample(original, i)
            let difference = sample(pcm, i) - expected
            energy += expected * expected
            error += difference * difference
        }
        return error > 0 && error * 100 <= energy
    }

    func receive(_ event: Event, session: String, call: Int) throws {
        // A frame dropped before transmission need not consume a wire sequence.
        // Require increasing sequence numbers AND increasing source positions.
        guard event.type == "voice_frame", event.session == session, event.call == call,
              let sequence = event.seq, sequence < UInt64(sent),
              lastSequence.map({ $0 < sequence }) ?? true,
              let encoded = event.data, encoded.utf8.count == 856,
              let pcm = Data(base64Encoded: encoded), pcm.count == 640,
              pcm.base64EncodedString() == encoded,
              let position = pending.firstIndex(where: { matches(pcm, $0) }) else { throw Failed() }
        pending.removeFirst(position + 1)
        lastSequence = sequence
        received += 1
    }
}

private extension Endpoint {
    @discardableResult
    func control(_ state: String, from other: Endpoint, call: Int? = nil, fresh: Bool = false,
                 trailing: MediaProbe? = nil) throws -> Int {
        var event = try bridge.nextEvent()
        // A datagram already in flight may precede the reliable hangup. Check
        // it against the remaining bounded set. No media is legal after ended.
        if let trailing, let call {
            while event.type == "voice_frame" {
                try trailing.receive(event, session: session, call: call)
                event = try bridge.nextEvent()
            }
        }
        guard event.type == "voice", event.peer == other.id, let token = event.session, let number = event.call,
              event.state == state, event.muted == false else { throw Failed() }
        if fresh {
            try check(token != session && token.wholeMatch(of: /[0-9a-f]{16}/) != nil)
            session = token
        }
        try check(token == session && (call.map { $0 == number } ?? (1...2_147_483_647).contains(number)))
        return number
    }

    func offer(_ remote: Endpoint) throws -> Int {
        try bridge.submit(Command(type: "voice_call", session: session))
        let call = try control("dialing", from: remote)
        try remote.control("ringing", from: self, call: call)
        return call
    }

    func hangup(_ remote: Endpoint, call: Int, inbound: MediaProbe? = nil, outbound: MediaProbe? = nil) throws {
        try bridge.submit(Command(type: "voice_end", session: session, call: call))
        for (local, other, probe) in [(self, remote, inbound), (remote, self, outbound)] {
            try local.control("ended", from: other, call: call, trailing: probe)
            try local.control("ready", from: other, call: 0)
        }
    }

    func exerciseVoice(_ remote: Endpoint, profile: Profile) throws {
        let declined = try offer(remote)
        try remote.hangup(self, call: declined)
        let call = try offer(remote)
        try check(call != declined)
        try remote.bridge.submit(Command(type: "voice_accept", session: remote.session, call: call))
        try remote.control("active", from: self, call: call)
        try control("active", from: remote, call: call)

        let outbound = MediaProbe(period: 64, profile: profile)
        let inbound = MediaProbe(period: 40, profile: profile)
        func drain(milliseconds: Int) throws {
            let until = ContinuousClock.now + .milliseconds(milliseconds)
            repeat {
                if let frame = try bridge.poll() {
                    try inbound.receive(frame, session: session, call: call)
                }
                if let frame = try remote.bridge.poll() {
                    try outbound.receive(frame, session: remote.session, call: call)
                }
                Thread.sleep(forTimeInterval: 0.005)
            } while ContinuousClock.now < until
        }
        for _ in 0..<18 {
            try bridge.submit(Command(type: "voice_frame", session: session, call: call, data: outbound.payload()))
            try remote.bridge.submit(Command(type: "voice_frame", session: remote.session, call: call,
                                             data: inbound.payload()))
            try drain(milliseconds: 20)
        }
        try drain(milliseconds: profile == .direct ? 160 : 800)
        try hangup(remote, call: call, inbound: inbound, outbound: outbound)
        let minimum = profile == .direct ? 12 : 4
        try check(inbound.received >= minimum && outbound.received >= minimum)
    }
}
#endif

@main private enum Loopback {
    static func run() throws {
        guard CommandLine.arguments.count >= 2,
              let tmp = ProcessInfo.processInfo.environment["TMPDIR"] else { throw Failed() }
        let profile: Profile
        let flags = CommandLine.arguments.dropFirst(2)
        #if MM_VOICE
        try check(flags.first == "--voice" && mm_voice_version() == 1)
        let options = Array(flags.dropFirst())
        #else
        let options = Array(flags)
        #endif
        switch options {
        case []: profile = .direct
        case ["--use-public-relays"]: profile = .relay
        case ["--use-public-relays", "--peer"],
             ["--use-public-relays", "--peer", "--require-direct"]: profile = .peer
        default: throw Failed()
        }
        let requireDirect = options.contains("--require-direct")
        let work = URL(fileURLWithPath: tmp, isDirectory: true)
        let child = try JavaPeer(java: CommandLine.arguments[1], work: tmp)
        defer { child.close() }
        defer { Bridge.stop() }
        let swift = try Endpoint(SwiftPeer(), in: work, profile: profile)
        let java = try Endpoint(child, in: work, profile: profile)
        try check(swift.id != java.id)
        try child.checkBounds()
        if profile != .direct {
            try swift.reject(swift.invite, code: "self_peer")
            try java.reject("mm1." + String(repeating: "A", count: 72), code: "invalid_invite")
        }
        if profile == .peer {
            try java.reject("mmr1." + String(swift.invite.dropFirst(5)), code: "invalid_invite")
        }
        try swift.request(java, accept: false)
        try swift.request(java, accept: true, requireDirect: requireDirect)
        #if MM_VOICE
        try swift.exerciseVoice(java, profile: profile)
        #endif
        try swift.send("សួស្តី 🌿\n\te\u{301}", tag: 1, to: java)
        try java.send("តបវិញ 🥭\n\"backslash\" \\ 👋🏽", tag: 1, to: swift)
        try java.end(swift)
        try java.request(swift, accept: true, requireDirect: requireDirect)
        #if MM_VOICE
        try java.exerciseVoice(swift, profile: profile)
        #endif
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
