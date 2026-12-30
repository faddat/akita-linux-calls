// SPDX-License-Identifier: GPL-2.0-only
import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

extension Offline {
    private static func scanChecks(local: String, relay: String, peer: String) throws {
        var state = Session()
        precondition(InviteScan(state) == nil)
        state.phase = .listening
        state.address = "192.168.4.6:333"
        state.myID = String(repeating: "ab", count: 32)
        var pending: InviteScan?
        let invalid: [[String?]] = [[], [nil], [local, nil], [local, local], [local, relay],
                                   [relay], [peer], ["https://example.invalid"]]
        for batch in invalid {
            let request = InviteScan(state)!
            pending = request
            precondition((try? state.receiveScan(batch, from: request, pending: &pending)) == nil)
            precondition(pending == nil && state.pendingInvite.isEmpty && state.phase == .listening)
        }
        // A cancelled scan cannot consume a new sheet's callback, even in the same session.
        let cancelled = InviteScan(state)!
        let current = InviteScan(state)!
        pending = current
        precondition((try? state.receiveScan([local], from: cancelled, pending: &pending)) == nil)
        precondition(pending?.id == current.id && state.pendingInvite.isEmpty)
        try state.receiveScan([local], from: current, pending: &pending)
        precondition(pending == nil && state.pendingInvite == local && state.phase == .listening)
        precondition(InviteScan(state) == nil)
        state.pendingInvite = ""
        precondition((try? state.receiveScan([local], from: current, pending: &pending)) == nil)
        precondition(state.pendingInvite.isEmpty)

        let stale = InviteScan(state)!
        pending = stale
        state.pendingInvite = "typed"
        precondition(!stale.isCurrent(in: state))
        precondition((try? state.receiveScan([local], from: stale, pending: &pending)) == nil)
        precondition(state.pendingInvite == "typed")
        state.pendingInvite = ""
        state.phase = .incoming
        precondition(!stale.isCurrent(in: state) && InviteScan(state) == nil)
        state = Session()
        state.phase = .listening
        pending = stale
        precondition((try? state.receiveScan([local], from: stale, pending: &pending)) == nil)
        precondition(state.pendingInvite.isEmpty)
        state.profile = .relay
        let currentRelay = InviteScan(state)!
        pending = currentRelay
        try state.receiveScan([relay], from: currentRelay, pending: &pending)
        precondition(state.pendingInvite == relay && state.phase == .listening)
        state.pendingInvite = ""
        let oldMode = InviteScan(state)!
        pending = oldMode
        state.profile = .peer
        precondition(!oldMode.isCurrent(in: state))
        precondition((try? state.receiveScan([peer], from: oldMode, pending: &pending)) == nil)
        let mismatched: [[String?]] = [[relay], [local], [relay, peer]]
        for batch in mismatched {
            let request = InviteScan(state)!
            pending = request
            precondition((try? state.receiveScan(batch, from: request, pending: &pending)) == nil)
            precondition(pending == nil && state.pendingInvite.isEmpty)
        }
        let currentPeer = InviteScan(state)!
        pending = currentPeer
        try state.receiveScan([peer], from: currentPeer, pending: &pending)
        precondition(pending == nil && state.pendingInvite == peer && state.phase == .listening)
        print("Synthetic live QR checks passed without camera access.")
    }

    private static func png(_ image: CGImage) -> Data {
        let data = NSMutableData()
        let dest = CGImageDestinationCreateWithData(data, UTType.png.identifier as CFString, 1, nil)!
        CGImageDestinationAddImage(dest, image, nil)
        precondition(CGImageDestinationFinalize(dest))
        return data as Data
    }

    private static func canvas(_ width: Int, _ height: Int) -> CGContext {
        let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                            bytesPerRow: 0, space: CGColorSpaceCreateDeviceGray(),
                            bitmapInfo: CGImageAlphaInfo.none.rawValue)!
        ctx.setFillColor(gray: 1, alpha: 1)
        ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        return ctx
    }

    static func qrChecks(useScanner: Bool) throws {
        // Entirely synthetic. No files, identities, camera or live endpoint.
        func ticket(_ prefix: String, _ bytes: [UInt8]) -> String {
            prefix + Data(bytes).base64EncodedString().replacingOccurrences(of: "=", with: "")
                .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
        }
        let id = [UInt8](repeating: 0xfa, count: 32)
        let token = [UInt8](repeating: 0xbb, count: 16)
        let direct = ticket("mm1.", id + [192, 168, 4, 5, 1, 2] + token)
        // Identical bytes for both Internet modes make the prefix check decisive.
        let internet = id + token + Array("https://synthetic.relay.n0.iroh.link./".utf8)
        let relay = ticket("mmr1.", internet)
        let peer = ticket("mmp1.", internet)
        try scanChecks(local: direct, relay: relay, peer: peer)
        guard let first = InviteQR.image(direct), let second = InviteQR.image(relay),
              let third = InviteQR.image(peer) else { throw QRProblem.unavailable }
        // Exercise ImageIO and all selection rules even on headless hosts without Vision support.
        let local = try InviteQR.decode(png(first)) { image in
            precondition(image.width == first.width && image.height == first.width)
            return [direct]
        }
        let remote = try InviteQR.decode(png(second)) { _ in [relay] }
        let peerCode = try InviteQR.decode(png(third)) { _ in [peer] }
        let possible: [[String?]] = [[], [nil], [local, nil], [local, remote], [remote, remote],
                                     [remote, peerCode]]
        for payloads in possible {
            precondition((try? InviteQR.decode(png(first)) { _ in payloads }) == nil)
        }
        for data in [png(canvas(4609, 10).makeImage()!), Data(count: InviteQR.byteLimit + 1)] {
            precondition((try? InviteQR.decode(data) { _ in preconditionFailure("Unbounded decode") }) == nil)
        }
        if useScanner {
            let both = canvas(first.width + second.width, max(first.height, second.height))
            both.draw(first, in: CGRect(x: 0, y: 0, width: first.width, height: first.height))
            both.draw(second, in: CGRect(x: first.width, y: 0, width: second.width, height: second.height))
            let duplicate = canvas(first.width * 2, first.height)
            for x in [0, first.width] {
                duplicate.draw(first, in: CGRect(x: x, y: 0, width: first.width, height: first.height))
            }
            for forced in [true, false] {
                func read(_ data: Data) throws -> String {
                    if forced { return try InviteQR.decode(data, detect: InviteQR.softwareBarcodes) }
                    return try InviteQR.decode(data)
                }
                let decoded = try read(png(first)), decodedRelay = try read(png(second))
                let decodedPeer = try read(png(third))
                precondition(decoded == direct && decodedRelay == relay && decodedPeer == peer)
                for image in [both, duplicate, canvas(200, 200)] {
                    do {
                        _ = try read(png(image.makeImage()!))
                        preconditionFailure("Expected one code only")
                    } catch QRProblem.count {}
                }
            }
            print("Software and default QR round trips and code count checks passed.")
        }

        var state = Session()
        state.phase = .listening
        state.address = "192.168.4.6:333"
        let sharing = state.sharingID
        state.myID = String(repeating: "ab", count: 32)
        for invalid in [relay, peer, "https://example.invalid", direct + "\n", direct + "=", "mm1.x",
                        ticket("mm1.", id + [1, 1, 1, 1, 1, 2] + token),
                        ticket("mm1.", id + [127, 0, 0, 1, 1, 2] + token),
                        ticket("mm1.", id + [192, 168, 4, 5, 0, 0] + token)] {
            precondition((try? state.importQR(invalid, sharing: sharing)) == nil)
        }
        precondition(state.pendingInvite.isEmpty)
        state.myID = String(repeating: "fa", count: 32)
        precondition((try? state.importQR(local, sharing: sharing)) == nil)
        state.myID = String(repeating: "ab", count: 32)
        state.pendingInvite = " "
        precondition((try? state.importQR(local, sharing: sharing)) == nil && state.pendingInvite == " ")
        state.pendingInvite = ""
        try state.importQR(local, sharing: sharing)
        precondition(state.pendingInvite == direct && state.phase == .listening)
        state = Session()
        precondition(state.pendingInvite.isEmpty)
        state.phase = .listening
        precondition((try? state.importQR(local, sharing: sharing)) == nil)
        state.profile = .relay
        let next = state.sharingID
        for invalid in [direct, peer, "mmr1.abcd", relay + "A",
                        ticket("mmr1.", id + token + Array("https://example.invalid/".utf8))] {
            precondition((try? state.importQR(invalid, sharing: next)) == nil)
        }
        try state.importQR(remote, sharing: next)
        precondition(state.pendingInvite == relay && state.phase == .listening)
        precondition(state.connect()?.invite == relay)

        state = Session()
        state.profile = .relay
        state.setTryDirect(true)
        state.phase = .listening
        let peerShare = state.sharingID
        for invalid in [local, remote, "mmp1.abcd", peer + "=",
                        ticket("mmp1.", id + token + Array("https://example.invalid/".utf8))] {
            precondition((try? state.importQR(invalid, sharing: peerShare)) == nil)
        }
        state.myID = String(repeating: "fa", count: 32)
        precondition((try? state.importQR(peerCode, sharing: peerShare)) == nil)
        state.myID = String(repeating: "ab", count: 32)
        precondition((try? state.importQR(peerCode, sharing: next)) == nil)
        try state.importQR(peerCode, sharing: peerShare)
        precondition(state.pendingInvite == peer && state.phase == .listening)
        precondition(state.connect()?.invite == peer)
        print("Offline QR rendering, image limits and import rules passed with synthetic scanner results.")
    }
}
