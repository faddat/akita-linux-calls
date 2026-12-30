// SPDX-License-Identifier: GPL-2.0-only
// Offscreen macOS windows with real SwiftUI views, controllers, timers and Rust cores.
import AppKit
import Darwin
import SwiftUI

private struct Failure: Error {}

private func require(_ value: Bool) throws {
    if !value { throw Failure() }
}

private func checkStorage() throws -> URL {
    let env = ProcessInfo.processInfo.environment
    guard let path = env["HOME"], path.hasPrefix("/"), path == env["CFFIXED_USER_HOME"],
          path == env["TMPDIR"] else { throw Failure() }
    var meta = stat()
    try require(lstat(path, &meta) == 0 && meta.st_uid == getuid() && meta.st_mode == S_IFDIR | 0o700)
    let root = URL(fileURLWithPath: path, isDirectory: true)
    let base = try FileManager.default.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                           appropriateFor: nil, create: false)
    // Foundation can shorten /private/var to /var and /private/tmp to /tmp.
    // Resolve the existing home first, then reject redirects below it.
    let library = base.deletingLastPathComponent()
    let home = library.deletingLastPathComponent()
    try require(home.resolvingSymlinksInPath().path == root.resolvingSymlinksInPath().path &&
                library.lastPathComponent == "Library" && base.lastPathComponent == "Application Support")
    for folder in [library, base] {
        if lstat(folder.path, &meta) == 0 {
            try require(meta.st_uid == getuid() && meta.st_mode & S_IFMT == S_IFDIR)
        } else { try require(errno == ENOENT) }
    }
    let identity = base.appendingPathComponent("ManjaroMobileChat")
    try require(lstat(identity.path, &meta) != 0 && errno == ENOENT)
    for fd in [STDIN_FILENO, STDOUT_FILENO] {
        try require(fstat(fd, &meta) == 0 && meta.st_mode & S_IFMT == S_IFIFO)
    }
    return base
}

// Mac and Android exchange only the public ID, PNG size and invite image
// over private pipes. Both must read the picture before they can dial.
private func imageHello(_ id: String, _ invite: String) throws -> Data {
    guard let image = InviteQR.image(invite),
          let png = NSBitmapImageRep(cgImage: image).representation(using: .png, properties: [:]),
          !png.isEmpty, png.count <= 256 * 1024 else { throw Failure() }
    return Data((id + String(format: "%08x", png.count)).utf8) + png
}

private func exchange(_ bytes: Data, replySize: Int? = nil) throws -> Data {
    try FileHandle.standardOutput.write(contentsOf: bytes)
    return try receive(replySize ?? bytes.count)
}

private func receive(_ count: Int) throws -> Data {
    var result = Data()
    while result.count < count {
        guard let block = try FileHandle.standardInput.read(upToCount: count - result.count),
              !block.isEmpty else { throw Failure() }
        result.append(block)
    }
    return result
}

private func barrier(_ stage: UInt8) throws {
    let value = Data([stage])
    let answer = try exchange(value)
    try require(value == answer)
}

private func loopback(_ id: String, _ invite: String) throws -> String {
    try require(Session.validID(id) && invite.utf8.count == 76 && invite.hasPrefix("mm1."))
    let payload = invite.dropFirst(4).replacingOccurrences(of: "-", with: "+")
        .replacingOccurrences(of: "_", with: "/")
    guard let data = Data(base64Encoded: payload), data.count == 54,
          data[32..<36].elementsEqual([127, 0, 0, 1]) else { throw Failure() }
    try require(data.prefix(32).map { String(format: "%02x", $0) }.joined() == id)
    let port = Int(data[36]) * 256 + Int(data[37])
    try require(port >= 1024)
    return "127.0.0.1:\(port)"
}

@MainActor private func wait(_ condition: () -> Bool) throws {
    let deadline = ContinuousClock.now + .seconds(12)
    while !condition() {
        try require(ContinuousClock.now < deadline)
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.04))
    }
}

@MainActor private func draw(_ view: NSView) throws {
    // Never persist pixels. A sharing view can contain a private invite.
    RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.12))
    view.layoutSubtreeIfNeeded()
    guard let image = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { throw Failure() }
    view.cacheDisplay(in: view.bounds, to: image)
    try require(image.pixelsWide >= 870 && image.pixelsHigh >= 630)
    try require((image.representation(using: .png, properties: [:])?.count ?? 0) > 10_000)
}

@MainActor private func test(first: Bool, activity: Bool) throws {
    let base = try checkStorage()
    let app = NSApplication.shared
    app.setActivationPolicy(.prohibited)
    let model = Controller()
    let rect = NSRect(x: 0, y: 0, width: first ? 870 : 1010, height: first ? 630 : 710)
    let window = NSWindow(contentRect: rect, styleMask: .borderless, backing: .buffered, defer: false)
    window.isReleasedWhenClosed = false
    window.appearance = NSAppearance(named: .darkAqua)
    let shell = ChatShell(model: model).environment(\.scenePhase, .active).environment(\.colorScheme, .dark)
    let view = NSHostingView(rootView: shell)
    view.frame = rect
    window.contentView = view
    defer { window.close() }
    try draw(view)
    model.select(.relay)
    try draw(view)
    try require(model.state.phase == .offline && model.state.profile == .relay)
    try require(!FileManager.default.fileExists(atPath: base.appendingPathComponent("ManjaroMobileChatRelay").path))
    model.select(.direct)
    model.selected = .loopback
    model.start()
    try wait { model.state.phase == .listening }
    try draw(view)
    let id = model.state.myID, invite = model.state.invite
    let local = try loopback(id, invite)
    try require(local == model.state.address)
    let outgoing = activity ? try imageHello(id, invite) : Data((id + invite).utf8)
    let hello = try exchange(outgoing, replySize: activity ? 72 : 140)
    let peer = String(decoding: hello.prefix(64), as: UTF8.self)
    let payload = String(decoding: hello.dropFirst(64), as: UTF8.self)
    let ticket: String
    if activity {
        guard payload.wholeMatch(of: #/[0-9a-f]{8}/#) != nil,
              let size = Int(payload, radix: 16), (1...262144).contains(size) else { throw Failure() }
        ticket = try InviteQR.decode(receive(size))
    } else {
        ticket = payload
    }
    let remote = try loopback(peer, ticket)
    try require(peer != id && remote != local)
    for attempt in 0...2 {
        let caller = attempt == 1 ? !first : first
        if caller {
            if activity {
                let sharing = model.state.sharingID
                try model.state.importQR(ticket, sharing: sharing)
                try require(model.state.phase == .listening && model.state.pendingInvite == ticket)
            } else {
                model.state.pendingInvite = ticket
            }
            model.connect()
        } else {
            try wait { model.state.phase == .incoming }
            try require(model.state.peer == peer)
            try draw(view)
            model.answer(attempt > 0, expected: peer)
        }
        if attempt == 0 {
            try wait { model.state.phase == .listening }
            try require(model.state.notice == "Request declined.")
        } else {
            try wait { model.state.phase == .connected }
            try require(model.state.peer == peer)
            try barrier(1)
            for (index, text) in ["សួស្តី 🌿\nHello!", String(repeating: "🌏", count: 1024)].enumerated() {
                let send = (index == 0) == caller
                if send {
                    model.state.draft = text
                    model.send()
                }
                try wait {
                    guard model.state.messages.count == index + 1,
                          let last = model.state.messages.last else { return false }
                    return last.text == text && last.delivery == (send ? .delivered : .incoming)
                }
                try draw(view)
                try barrier(UInt8(2 + index))
            }
            if !caller { model.disconnect() }
            try wait { model.state.phase == .listening }
        }
        try require(model.state.messages.isEmpty && model.state.peer.isEmpty)
        try barrier(4)
    }
    model.stop()
    try wait { model.state.phase == .offline }
    model.selected = .loopback
    model.start()
    try wait { model.state.phase == .listening }
    try require(model.state.myID == id && model.state.invite != invite)
    let restarted = try loopback(id, model.state.invite)
    try require(restarted == model.state.address)
    model.stop()
    try wait { model.state.phase == .offline }
    try require(model.state.messages.isEmpty && model.state.invite.isEmpty)
    try barrier(5)
}

@main private enum WindowTest {
    static func main() {
        signal(SIGPIPE, SIG_IGN)
        umask(0o077)
        do {
            let args = CommandLine.arguments
            try require(args.count == 2 && ["first", "second", "activity"].contains(args[1]))
            try test(first: args[1] == "first", activity: args[1] == "activity")
        } catch { exit(1) }
    }
}
