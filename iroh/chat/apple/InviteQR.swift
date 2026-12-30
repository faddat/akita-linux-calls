// SPDX-License-Identifier: GPL-2.0-only
import CoreImage.CIFilterBuiltins
import Darwin
import Foundation
import ImageIO
import UniformTypeIdentifiers
import Vision

enum QRProblem: String, Error {
    case unreadable = "Choose a readable PNG, JPEG or HEIC image."
    case tooLarge = "Choose an image up to 8 MiB and 13 megapixels, with each side at most 4,608 pixels."
    case count = "Choose a single image showing exactly one clear QR code."
    case frame = "Scan again with just one clear invite QR code in view."
    case unavailable = "QR recognition is unavailable. Paste the private invite instead."
    case invalid = "This QR code isn’t a chat invite for the current mode. Check both devices."
    case own = "This is your own invite. Choose the other person’s code."
    case occupied = "Clear the invite field before importing a QR image."
    case expired = "Sharing changed. Choose the image again."
}

enum InviteQR {
    static let types: [UTType] = [.png, .jpeg, .heic]
    static let byteLimit = 8 * 1024 * 1024

    // Render only on request. Include a white quiet zone even in dark mode.
    static func image(_ invite: String) -> CGImage? {
        guard Session.validInvite(invite) else { return nil }
        let filter = CIFilter.qrCodeGenerator()
        filter.message = Data(invite.utf8)
        filter.correctionLevel = "M"
        guard let code = filter.outputImage, let pixels = code.cgImage ??
            CIContext(options: [.cacheIntermediates: false]).createCGImage(code, from: code.extent)
            else { return nil }
        let side = (pixels.width + 8) * 8
        guard let ctx = CGContext(data: nil, width: side, height: side, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGImageAlphaInfo.none.rawValue)
            else { return nil }
        let frame = CGRect(x: 0, y: 0, width: side, height: side)
        ctx.setFillColor(gray: 1, alpha: 1)
        ctx.fill(frame)
        ctx.interpolationQuality = .none
        ctx.draw(pixels, in: frame.insetBy(dx: 32, dy: 32))
        return ctx.makeImage()
    }

    static func read(_ url: URL) throws -> String {
        guard url.isFileURL else { throw QRProblem.unreadable }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        let fd = open(url.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK)
        guard fd >= 0 else { throw QRProblem.unreadable }
        let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? file.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_size > 0
            else { throw QRProblem.unreadable }
        guard info.st_size <= byteLimit else { throw QRProblem.tooLarge }
        guard let data = try file.read(upToCount: byteLimit + 1), data.count == info.st_size
            else { throw QRProblem.unreadable }
        return try decode(data)
    }

    static func decode(_ data: Data, detect: (CGImage) throws -> [String?] = barcodes) throws -> String {
        guard data.count <= byteLimit else { throw QRProblem.tooLarge }
        let options = [kCGImageSourceShouldCache: false] as CFDictionary
        guard let source = CGImageSourceCreateWithData(data as CFData, options),
              let type = CGImageSourceGetType(source), types.contains(where: { $0.identifier == type as String })
            else { throw QRProblem.unreadable }
        guard CGImageSourceGetCount(source) == 1 else { throw QRProblem.count }
        guard let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, options) as? [CFString: Any],
              let width = properties[kCGImagePropertyPixelWidth] as? Int,
              let height = properties[kCGImagePropertyPixelHeight] as? Int else { throw QRProblem.unreadable }
        // Check both axes before multiplying or decoding any pixels.
        guard (1...4608).contains(width), (1...4608).contains(height), width * height <= 13_000_000
            else { throw QRProblem.tooLarge }
        let resize: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: 2048,
        ]
        guard let image = CGImageSourceCreateThumbnailAtIndex(source, 0, resize as CFDictionary)
            else { throw QRProblem.unreadable }
        let codes = try detect(image)
        guard codes.count == 1, let text = codes[0] else { throw QRProblem.count }
        return text
    }

    private static func barcodes(_ image: CGImage) throws -> [String?] {
        let request = VNDetectBarcodesRequest()
        request.symbologies = [.qr]
        if (try? VNImageRequestHandler(cgImage: image).perform([request])) != nil,
           let results = request.results, !results.isEmpty {
            // Never retry a detected multi-code image as a single code.
            return results.map(\.payloadStringValue)
        }
        return try softwareBarcodes(image)
    }

    // Some hosts cannot load Vision's barcode model. Process the same bounded
    // thumbnail locally. No second file read, camera, network or chat state.
    static func softwareBarcodes(_ image: CGImage) throws -> [String?] {
        let width = image.width, height = image.height
        guard (64...2048).contains(width), (64...2048).contains(height) else { return [] }
        var grayscale = [UInt8](repeating: 255, count: width * height)
        return try grayscale.withUnsafeMutableBufferPointer { buffer in
            guard let start = buffer.baseAddress,
                  let ctx = CGContext(data: start, width: width, height: height, bitsPerComponent: 8,
                                      bytesPerRow: width, space: CGColorSpaceCreateDeviceGray(),
                                      bitmapInfo: CGImageAlphaInfo.none.rawValue)
                else { throw QRProblem.unavailable }
            ctx.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
            ctx.flush()
            guard let code = mm_qr_decode(start, UInt32(buffer.count), UInt32(width), UInt32(height))
                else { return [] }
            defer { mm_free(code) }
            return [String(cString: code)]
        }
    }

    // Check the canonical v1 envelope before filling the field. The Rust core
    // still authenticates the peer and enforces its exact relay map on Connect.
    static func peerID(_ text: String, profile: Profile, address: String) throws -> String {
        let prefix = profile == .direct ? "mm1." : "mmr1."
        guard profile.acceptsInvite(text), text.hasPrefix(prefix), !text.contains(where: { "+/=".contains($0) })
            else { throw QRProblem.invalid }
        let encoded = text.dropFirst(prefix.count).replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        let padded = encoded + String(repeating: "=", count: (4 - encoded.utf8.count % 4) % 4)
        guard let raw = Data(base64Encoded: padded), raw.base64EncodedString() == padded
            else { throw QRProblem.invalid }
        switch profile {
        case .direct:
            guard raw.count == 54 else { throw QRProblem.invalid }
            let host = raw[32..<36].map(String.init).joined(separator: ".")
            guard Interface.allowed(host), (host == "127.0.0.1") == address.hasPrefix("127.0.0.1:"),
                  raw[36] != 0 || raw[37] != 0 else { throw QRProblem.invalid }
        case .relay:
            guard let url = String(data: raw.dropFirst(48), encoding: .ascii),
                  url.wholeMatch(of: #/https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.relay\.n0\.iroh\.link\.//#) != nil
                else { throw QRProblem.invalid }
        }
        return raw.prefix(32).map { String(format: "%02x", $0) }.joined()
    }
}

// Each presentation has its own ID, even if the user cancels and scans again
// while sharing the same invitation.
struct InviteScan: Identifiable, Sendable {
    let id = UUID()
    let sharing: UUID
    let profile: Profile

    init?(_ state: Session) {
        guard state.phase == .listening, state.pendingInvite.isEmpty else { return nil }
        sharing = state.sharingID
        profile = state.profile
    }

    func isCurrent(in state: Session) -> Bool {
        state.sharingID == sharing && state.profile == profile &&
            state.phase == .listening && state.pendingInvite.isEmpty
    }
}

extension Session {
    mutating func receiveScan(_ codes: [String?], from request: InviteScan, pending: inout InviteScan?) throws {
        guard pending?.id == request.id else { throw QRProblem.expired }
        pending = nil
        guard request.profile == profile else { throw QRProblem.expired }
        guard codes.count == 1, let text = codes[0] else { throw QRProblem.frame }
        try importQR(text, sharing: request.sharing)
    }

    mutating func importQR(_ text: String, sharing: UUID) throws {
        guard phase == .listening, sharingID == sharing else { throw QRProblem.expired }
        guard pendingInvite.isEmpty else { throw QRProblem.occupied }
        guard try InviteQR.peerID(text, profile: profile, address: address) != myID else { throw QRProblem.own }
        pendingInvite = text
        notice = nil
    }
}
