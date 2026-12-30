// SPDX-License-Identifier: GPL-2.0-only
// macOS fixture. The parent controls one disposable Swift endpoint over private pipes.
import Darwin
import Foundation

private struct Failure: Error {}
private func check(_ condition: Bool) throws {
    if !condition { throw Failure() }
}

private func line() throws -> Data {
    var data = Data()
    while true {
        let byte = getchar()
        if byte == 10 { return data }
        guard byte > 0, byte != 13, data.count < 32_768 else { throw Failure() }
        data.append(UInt8(byte))
    }
}

private func reply(_ data: Data) throws {
    try check(data.count <= 32_768 && !data.contains(10))
    try FileHandle.standardOutput.write(contentsOf: data + Data([10]))
}

private func directory(_ path: String) throws {
    var info = stat()
    try check(lstat(path, &info) == 0 && info.st_mode == S_IFDIR | 0o700 && info.st_uid == getuid())
}

private func keyCheck(_ path: String) throws {
    try directory(path)
    try check(FileManager.default.contentsOfDirectory(atPath: path) == ["identity"])
    var info = stat()
    try check(lstat(path + "/identity", &info) == 0 && info.st_mode == S_IFREG | 0o600 &&
              info.st_uid == getuid() && info.st_nlink == 1 && info.st_size == 32)
}

// Use the entire v1 envelope. Neither a relay nor another LAN host is a valid test destination.
private func loopback(_ invite: String) throws -> (id: String, port: Int) {
    guard invite.hasPrefix("mm1."), invite.utf8.count == 76,
          !invite.contains("+"), !invite.contains("/") else { throw Failure() }
    let encoded = invite.dropFirst(4).replacingOccurrences(of: "-", with: "+")
        .replacingOccurrences(of: "_", with: "/")
    guard let raw = Data(base64Encoded: encoded), raw.count == 54,
          raw[32..<36].elementsEqual([127, 0, 0, 1]) else { throw Failure() }
    let port = Int(raw[36]) * 256 + Int(raw[37])
    try check(port != 0)
    return (raw.prefix(32).map { String(format: "%02x", $0) }.joined(), port)
}

// Build a fresh app Command from only the fields used by the test protocol.
private func command(_ data: Data) throws -> Command {
    guard let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any],
          let type = obj["type"] as? String else { throw Failure() }
    switch type {
    case "connect":
        guard obj.count == 2, let invite = obj["invite"] as? String else { throw Failure() }
        _ = try loopback(invite)
        return Command(type: type, invite: invite)
    case "accept", "decline":
        guard obj.count == 2, let peer = obj["peer"] as? String, Session.validID(peer) else { throw Failure() }
        return Command(type: type, peer: peer)
    case "send":
        guard obj.count == 3, let number = obj["tag"] as? NSNumber,
              CFGetTypeID(number) != CFBooleanGetTypeID(),
              let tag = number as? Int, (1...2_147_483_647).contains(tag),
              let text = obj["text"] as? String, Session.validText(text) else { throw Failure() }
        return Command(type: type, tag: tag, text: text)
    case "disconnect":
        try check(obj.count == 1)
        return Command(type: type)
    default:
        throw Failure()
    }
}

private func encode(_ event: Event) throws -> Data {
    try check(event.relay == nil && event.profile == nil)
    var fields: [String: Any] = ["type": event.type]
    fields["id"] = event.id
    fields["addr"] = event.addr
    fields["invite"] = event.invite
    fields["peer"] = event.peer
    fields["tag"] = event.tag
    fields["text"] = event.text
    fields["code"] = event.code
    fields["reason"] = event.reason
    return try JSONSerialization.data(withJSONObject: fields)
}

private func serve(_ work: URL) throws {
    let start = try Command.start(.direct, in: work, host: "127.0.0.1")
    guard let path = start.dir, start.bind == "127.0.0.1", start.port == 0, start.profile == nil,
          URL(fileURLWithPath: path).deletingLastPathComponent().path == work.path else { throw Failure() }
    try directory(path)
    try check(FileManager.default.contentsOfDirectory(atPath: path).isEmpty)
    try check(Bridge.submit(start))
    defer { Bridge.stop() }
    try reply(Data("ok".utf8))
    var ready = false
    let prefix = Data("command ".utf8)
    while true {
        let request = try line()
        if request == Data("stop".utf8) { return }
        if request == Data("poll".utf8) {
            guard let event = Bridge.poll() else {
                try reply(Data("empty".utf8))
                continue
            }
            if event.type == "ready" {
                guard !ready, let ticket = event.invite else { throw Failure() }
                let destination = try loopback(ticket)
                try check(event.id == destination.id && event.addr == "127.0.0.1:\(destination.port)")
                try keyCheck(path)
                ready = true
            }
            try reply(encode(event))
        } else {
            try check(ready && request.starts(with: prefix))
            let cmd = try command(request.dropFirst(prefix.count))
            try check(Bridge.submit(cmd))
            try reply(Data("ok".utf8))
        }
    }
}

@main private enum ApplePeer {
    static func run() throws {
        guard CommandLine.arguments.count == 1, let tmp = ProcessInfo.processInfo.environment["TMPDIR"],
              tmp.hasPrefix("/") else { throw Failure() }
        for fd in [STDIN_FILENO, STDOUT_FILENO] {
            var info = stat()
            try check(isatty(fd) == 0 && fstat(fd, &info) == 0 && info.st_mode & S_IFMT == S_IFIFO)
        }
        try check(line() == Data("start".utf8))
        let root = URL(fileURLWithPath: tmp, isDirectory: true)
        try directory(root.path)
        let work = root.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try check(mkdir(work.path, 0o700) == 0)
        do {
            try directory(work.path)
            try serve(work)
            try check(Bridge.poll() == nil)
        } catch {
            try? FileManager.default.removeItem(at: work)
            throw error
        }
        try FileManager.default.removeItem(at: work)
        try reply(Data("ok".utf8))
    }

    static func main() {
        umask(0o077)
        signal(SIGPIPE, SIG_IGN)
        do { try run() } catch { exit(1) }
    }
}
