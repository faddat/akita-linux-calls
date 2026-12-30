// SPDX-License-Identifier: GPL-2.0-only
import Foundation

@main enum Offline {
    static func checkAddresses() {
        // Exercise device and simulator behavior without inspecting this Mac's interfaces.
        let wifi = Interface(name: "en0", host: "192.168.1.9")
        let wired = Interface(name: "en3", host: "169.254.1.2")
        let unusable: Set<Interface> = [.loopback, Interface(name: "en1", host: "0.0.0.0")]
        precondition(Interface.available([], includeLoopback: false).isEmpty)
        precondition(Interface.available(unusable, includeLoopback: false).isEmpty)
        precondition(Interface.available(unusable, includeLoopback: true) == [.loopback])
        precondition(Interface.available(unusable.union([wifi]), includeLoopback: false) == [wifi])
        let lan = Interface.available([wifi, wired, .loopback], includeLoopback: false)
        precondition(Set(lan) == [wifi, wired])
        precondition(Interface.available([wifi, wired]) == lan + [.loopback])
    }

    static func profiles(in root: URL, direct: URL) throws {
        var state = Session()
        precondition(state.phase == .offline && state.profile == .direct)
        precondition((try? Command.start(.direct, in: root)) == nil)
        let local = try Command.start(.direct, in: root, host: "127.0.0.1")
        let localBytes = try JSONEncoder().encode(local)
        let localKeys = try JSONSerialization.jsonObject(with: localBytes) as! [String: Any]
        precondition(Set(localKeys.keys) == ["type", "dir", "bind", "port"])
        precondition(local.dir == direct.path && local.bind == "127.0.0.1" && local.port == 0)
        let candidate = try Command.start(.relay, in: root)
        let bytes = try JSONEncoder().encode(candidate)
        let fields = try JSONDecoder().decode([String: String].self, from: bytes)
        let folder = try privateDirectory(in: root, profile: .relay)
        precondition(fields == ["type": "start", "profile": "relay", "dir": folder.path])
        precondition(folder != direct && candidate.dir != local.dir)
        let peer = try Command.start(.peer, in: root)
        let peerFields = try JSONDecoder().decode([String: String].self, from: JSONEncoder().encode(peer))
        precondition(peerFields == ["type": "start", "profile": "peer", "dir": folder.path])
        precondition(chmod(folder.path, 0o750) == 0)
        precondition((try? Command.start(.relay, in: root)) == nil)
        precondition((try? Command.start(.peer, in: root)) == nil)
        try FileManager.default.removeItem(at: folder)
        try FileManager.default.createSymbolicLink(at: folder, withDestinationURL: direct)
        precondition((try? Command.start(.relay, in: root)) == nil)
        precondition((try? Command.start(.peer, in: root)) == nil)
        try FileManager.default.removeItem(at: folder)

        let relayID = String(repeating: "d", count: 64)
        let ticket = "mmr1." + String(repeating: "b", count: 251)
        let eventBytes = try JSONEncoder().encode(["type": "ready", "profile": "relay",
                                                  "relay": "node.example.invalid",
                                                  "invite": ticket, "id": relayID])
        let ready = try JSONDecoder().decode(Event.self, from: eventBytes)
        for bad in ["mmr1.", "mmr1.a/b+", ticket + "a", "mm1.abcd", "mmr1.other.foo"] {
            precondition(!Profile.relay.acceptsInvite(bad))
        }
        precondition(!Profile.direct.acceptsInvite(ticket))
        state.phase = .starting
        precondition(state.consume(ready) != nil)
        state.profile = .relay
        precondition(state.consume(Event(type: "error", code: "relay_unavailable")) != nil)
        for host in ["", "node.invalid:443", "https://node.invalid", ".node", "node..invalid"] {
            var bad = ready
            bad.relay = host
            precondition(state.consume(bad) != nil)
        }
        var bad = ready
        bad.addr = "127.0.0.1:1"
        precondition(state.consume(bad) != nil)
        bad = ready
        bad.profile = nil
        precondition(state.consume(bad) != nil)
        precondition(state.consume(ready) == nil && state.address == "node.example.invalid")
        precondition(state.phase == .listening && state.profile == .relay && state.invite == ticket)
        state.pendingInvite = "mm1.abcd"
        precondition(state.connect() == nil)
        state.pendingInvite = "mmp1.abcd"
        precondition(state.connect() == nil)
        state.pendingInvite = "  mmr1.AB-01_ab\n"
        precondition(state.connect()?.invite == "mmr1.AB-01_ab")
        let sender = String(repeating: "f", count: 64)
        precondition(state.consume(Event(type: "connecting", peer: sender)) == nil)
        precondition(state.consume(Event(type: "connected", peer: sender)) == nil)
        precondition(state.consume(Event(type: "path", peer: sender, route: "direct")) == nil)
        precondition(state.route == nil)
        // Newer peers may have call controls. A text build must remain usable.
        let control = """
            {"type":"voice","peer":"\(sender)","state":"ringing",
             "session":"0123456789abcdef","call":2,"muted":false}
            """
        let extra = try JSONDecoder().decode(Event.self, from: Data(control.utf8))
        precondition(state.consume(extra) == nil && state.phase == .connected)
        precondition(state.consume(Event(type: "message", peer: sender, tag: 1, text: "hello")) == nil)
        precondition(state.messages.last?.text == "hello")
        state.draft = "reply"
        precondition(state.send()?.text == "reply")
        precondition(state.consume(Event(type: "error", code: "relay_lost")) != nil)
        precondition(state.consume(Event(type: "stopped")) != nil)
    }

    static func peerMode() throws {
        let own = String(repeating: "d", count: 64)
        let first = String(repeating: "e", count: 64)
        let second = String(repeating: "f", count: 64)
        let ticket = "mmp1." + String(repeating: "b", count: 251)
        precondition(Profile.peer.acceptsInvite(ticket))
        precondition(!Profile.relay.acceptsInvite(ticket) && !Profile.direct.acceptsInvite(ticket))
        for bad in ["mmp1.", "mmp1.a/b+", ticket + "a", "mmp1.foo.bar", "mm1.local", "mmr1.relay"] {
            precondition(!Profile.peer.acceptsInvite(bad))
        }

        var state = Session()
        state.setTryDirect(true)
        precondition(state.profile == .direct)
        state.profile = .relay
        state.setTryDirect(true)
        precondition(state.profile == .peer)
        state.setTryDirect(false)
        precondition(state.profile == .relay)
        state.setTryDirect(true)
        state.phase = .starting
        state.setTryDirect(false)
        precondition(state.profile == .peer)
        let ready = Event(type: "ready", id: own, profile: "peer", relay: "node.example.invalid", invite: ticket)
        var bad = ready
        bad.profile = "relay"
        bad.invite = "mmr1.fixture"
        precondition(state.consume(bad) == Session.peerUnavailable)
        precondition(state.consume(Event(type: "error", code: "invalid_start")) == Session.peerUnavailable)
        precondition(state.phase == .starting && state.profile == .peer && state.invite.isEmpty)
        bad = ready
        bad.invite = "mmr1.fixture"
        precondition(state.consume(bad) != nil)
        bad = ready
        bad.addr = "127.0.0.1:1"
        precondition(state.consume(bad) != nil)
        bad = ready
        bad.relay = "node.invalid:443"
        precondition(state.consume(bad) != nil)
        precondition(state.consume(ready) == nil && state.phase == .listening)
        precondition(state.address == "node.example.invalid" && state.invite == ticket)
        for wrong in ["mm1.abc", "mmr1.abc"] {
            state.pendingInvite = wrong
            precondition(state.connect() == nil && state.phase == .listening)
        }
        state.pendingInvite = "  mmp1.AB-01_ab\n"
        precondition(state.connect()?.invite == "mmp1.AB-01_ab")
        precondition(state.consume(Event(type: "connecting", peer: first)) == nil)

        let path = Event(type: "path", peer: first, route: "direct")
        precondition(state.consume(path) == nil && state.route == nil)
        precondition(state.consume(Event(type: "connected", peer: first)) == nil)
        precondition(state.route == .checking)
        state.setTryDirect(false)
        precondition(state.profile == .peer)
        for route in ["relay", "direct", "checking", "direct"] {
            let bytes = try JSONEncoder().encode(["type": "path", "peer": first, "route": route])
            let event = try JSONDecoder().decode(Event.self, from: bytes)
            precondition(state.consume(event) == nil && state.route?.rawValue == route)
        }
        precondition(state.consume(Event(type: "path", peer: second, route: "relay")) == nil)
        precondition(state.route == .direct && state.peer == first)
        precondition(state.consume(Event(type: "path", route: "relay")) == nil && state.route == .direct)
        for badPath in [Event(type: "path", peer: first), Event(type: "path", peer: first, route: "unknown")] {
            precondition(state.consume(badPath) == nil && state.route == .checking)
            precondition(state.consume(path) == nil && state.route == .direct)
        }
        state.draft = "private"
        precondition(state.send()?.text == "private")
        precondition(state.consume(Event(type: "disconnected", reason: "ended")) == nil)
        precondition(state.phase == .listening && state.route == nil && state.messages.isEmpty)
        precondition(state.consume(path) == nil && state.route == nil)

        precondition(state.consume(Event(type: "incoming", peer: second)) == nil)
        precondition(state.answer(true, expected: second)?.type == "accept")
        precondition(state.consume(Event(type: "connected", peer: second)) == nil)
        precondition(state.consume(path) == nil && state.route == .checking)
        precondition(state.consume(Event(type: "path", peer: second, route: "relay")) == nil)
        precondition(state.route == .relay && state.disconnect()?.type == "disconnect")
        precondition(state.route == nil)
        precondition(state.consume(Event(type: "path", peer: second, route: "direct")) == nil)
        precondition(state.route == nil)
        precondition(state.consume(Event(type: "disconnected", reason: "ended")) == nil)
        precondition(state.route == nil && state.profile == .peer)
    }

    static func main() throws {
        checkAddresses()
        try peerMode()
        do {
            let scan = CommandLine.arguments.last == "qr-check"
            try qrChecks(useScanner: scan)
            if scan { return } // The bridge checks below use the offline C stub.
        } catch QRProblem.unavailable {
            print("Apple QR processing unavailable on this host. Use check for synthetic scanner results.")
            exit(1)
        }
        for host in ["10.1.2.3", "172.16.0.1", "172.31.255.254", "192.168.1.5", "169.254.42.1", "127.0.0.1"] {
            precondition(Interface.allowed(host))
        }
        for host in ["0.0.0.0", "172.32.0.1", "172.15.0.1", "127.0.0.2", "::1", "169.254.0.3", "169.254.255.4", "10.2.3.256", "10..1.2.3"] {
            precondition(!Interface.allowed(host))
        }
        let root = URL(fileURLWithPath: ProcessInfo.processInfo.environment["TMPDIR"]!)
        let storage = try privateDirectory(in: root)
        try profiles(in: root, direct: storage)
        let reopened = try privateDirectory(in: root)
        precondition(reopened == storage)
        let flags = try storage.resourceValues(forKeys: [.isExcludedFromBackupKey])
        let exclusion = getxattr(storage.path, "com.apple.metadata:com_apple_backup_excludeItem", nil, 0, 0, 0)
        precondition(flags.isExcludedFromBackup == true || exclusion > 0)
        precondition(chmod(storage.path, 0o750) == 0)
        precondition((try? privateDirectory(in: root)) == nil)
        try FileManager.default.removeItem(at: storage)
        try FileManager.default.createSymbolicLink(at: storage, withDestinationURL: root)
        precondition((try? privateDirectory(in: root)) == nil)
        try FileManager.default.removeItem(at: storage)

        precondition(Session.validText(String(repeating: "💬", count: 1024)))
        precondition(!Session.validText(String(repeating: "💬", count: 1025)))
        precondition(!Session.validText(" \n\t  ") && !Session.validText("control\u{7f}"))
        precondition(!Session.validInvite(String(repeating: "a", count: 257)))
        precondition(!Session.validInvite("no spaces") && !Session.validInvite("…"))
        let a = String(repeating: "a", count: 64)
        let b = String(repeating: "b", count: 64)
        let c = String(repeating: "c", count: 64)
        precondition(!Session.validID(a.uppercased()) && !Session.validID(String(a.dropFirst())))
        var state = Session()
        state.phase = .starting
        let start = Command(type: "start", dir: root.path, bind: "127.0.0.1", port: 0)
        precondition(Bridge.submit(start))
        precondition(state.consume(Event(type: "ready", id: a, addr: "127.0.0.1:1", invite: "test")) == nil)
        precondition(state.consume(Event(type: "incoming", peer: b)) == nil)
        precondition(state.answer(true, expected: c) == nil)
        precondition(state.consume(Event(type: "connected", peer: b)) != nil)
        precondition(state.answer(false, expected: b)?.type == "decline")
        precondition(state.consume(Event(type: "disconnected", reason: "declined")) == nil)
        precondition(state.phase == .listening && state.peer.isEmpty)
        state.pendingInvite = " \ttest\n"
        precondition(state.connect()?.invite == "test")
        precondition(state.consume(Event(type: "error", code: "invalid_invite")) == nil)
        precondition(state.phase == .listening)
        precondition(state.consume(Event(type: "incoming", peer: b)) == nil)
        precondition(state.answer(true, expected: b)?.type == "accept")
        precondition(state.consume(Event(type: "connected", peer: c)) != nil)
        precondition(state.consume(Event(type: "connected", peer: b)) == nil)
        precondition(state.consume(Event(type: "path", peer: b, route: "relay")) == nil)
        precondition(state.route == nil)
        state.draft = "synthetic\r\nmessage"
        let command = state.send()!
        precondition(command.tag == 1 && command.text == "synthetic\nmessage" && Bridge.submit(command))
        precondition(state.consume(Event(type: "message", peer: c, tag: 1, text: "test")) != nil)
        precondition(state.consume(Event(type: "message", peer: b, tag: 1, text: "test")) == nil)
        precondition(state.consume(Bridge.poll()!) == nil && Bridge.poll() == nil)
        precondition(state.messages.map(\.delivery) == [.delivered, .incoming])
        precondition(state.disconnect()?.type == "disconnect")
        precondition(state.consume(Event(type: "disconnected", reason: "ended")) == nil)
        precondition(state.messages.isEmpty && state.draft.isEmpty && state.invite == "test")
        state.pendingInvite = "another"
        precondition(state.connect()?.type == "connect")
        precondition(state.consume(Event(type: "connecting", peer: c)) == nil)
        precondition(state.consume(Event(type: "connected", peer: c)) == nil)
        state.draft = "synthetic"
        precondition(state.send()?.tag == 2)
        for _ in 0..<31 {
            state.draft = "synthetic"
            precondition(state.send() != nil)
        }
        state.draft = "more"
        precondition(state.waitingForReceipts && state.send() == nil)
        precondition(state.consume(Event(type: "delivered", tag: 2)) == nil && state.canSend)
        Bridge.stop()
        print("Offline Swift state and C bridge checks passed.")
    }
}
