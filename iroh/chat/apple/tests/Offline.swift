// SPDX-License-Identifier: GPL-2.0-only
import Foundation

@main enum Offline {
    static func main() throws {
        for host in ["10.1.2.3", "172.16.0.1", "172.31.255.254", "192.168.1.5", "169.254.42.1", "127.0.0.1"] {
            precondition(Interface.allowed(host))
        }
        for host in ["0.0.0.0", "172.32.0.1", "172.15.0.1", "127.0.0.2", "::1", "169.254.0.3", "169.254.255.4", "10.2.3.256", "10..1.2.3"] {
            precondition(!Interface.allowed(host))
        }
        let root = URL(fileURLWithPath: ProcessInfo.processInfo.environment["TMPDIR"]!)
        let storage = try privateDirectory(in: root)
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
