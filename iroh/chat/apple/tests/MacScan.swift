// SPDX-License-Identifier: GPL-2.0-only
#if os(macOS) && MM_MAC_SCAN
import AVFoundation
import CoreAudio

// Compile with the Apple app sources, MM_WINDOW_CHECK, MM_MAC_SCAN and Stub.c.
// No window, discovery, authorization, camera or endpoint. MM_SCAN_PIXELS
// additionally exercises the real decoder on a generated QR video buffer.
@main
enum MacScanChecks {
    private static func camera(_ id: String = "fixture", name: String = "Sample camera",
                               transport: UInt32 = kAudioDeviceTransportTypeBuiltIn,
                               type: AVCaptureDevice.DeviceType = .builtInWideAngleCamera,
                               continuity: Bool = false, available: Bool = true,
                               videoOnly: Bool = true) -> MacCameraChoice? {
        MacCameraChoice(id: id, name: name, transport: transport, type: type,
                        continuity: continuity, available: available, videoOnly: videoOnly)
    }

    private static func image(width: Int = 640, height: Int = 480) -> CVPixelBuffer {
        var pixels: CVPixelBuffer?
        let result = CVPixelBufferCreate(nil, width, height, kCVPixelFormatType_32BGRA, nil, &pixels)
        precondition(result == kCVReturnSuccess)
        return pixels!
    }

    #if MM_SCAN_PIXELS
    private static func render(_ ticket: String, onto pixels: CVPixelBuffer, twice: Bool) {
        let code = InviteQR.image(ticket)!
        precondition(CVPixelBufferLockBaseAddress(pixels, []) == kCVReturnSuccess)
        defer { CVPixelBufferUnlockBaseAddress(pixels, []) }
        let context = CGContext(data: CVPixelBufferGetBaseAddress(pixels),
                                width: 1280, height: 720, bitsPerComponent: 8,
                                bytesPerRow: CVPixelBufferGetBytesPerRow(pixels),
                                space: CGColorSpaceCreateDeviceRGB(),
                                bitmapInfo: CGBitmapInfo.byteOrder32Little.rawValue |
                                    CGImageAlphaInfo.premultipliedFirst.rawValue)!
        context.setFillColor(gray: 1, alpha: 1)
        context.fill(CGRect(x: 0, y: 0, width: 1280, height: 720))
        context.interpolationQuality = .none
        let side = CGFloat(code.width)
        for x: CGFloat in (twice ? [320, 960] : [640]) {
            context.draw(code, in: CGRect(x: x - side / 2, y: 360 - side / 2, width: side, height: side))
        }
        context.flush()
    }
    #endif

    static func main() throws {
        let choice = camera()
        precondition(choice != nil && choice == camera())
        precondition(choice != camera("replacement") && choice != camera(name: "Renamed"))
        precondition(camera("") == nil && camera(name: "") == nil && camera(name: "bad\nname") == nil)
        precondition(camera(transport: kAudioDeviceTransportTypeVirtual) == nil)
        precondition(camera(type: .external) == nil && camera(type: .continuityCamera) == nil)
        precondition(camera(continuity: true) == nil && camera(available: false) == nil)
        precondition(camera(videoOnly: false) == nil)

        let pixels = image()
        var frames = MacQRFrames()
        var calls = 0
        for time: UInt64 in [0, 1, 249_999_999, 250_000_000, 150_000_000, 499_999_999] {
            let empty = try frames.read(pixels, at: time) { _ in calls += 1; return [] }
            precondition(empty == nil)
        }
        precondition(calls == 2)
        let batch = try frames.read(pixels, at: 500_000_000) { _ in ["first", nil, "third"] }
        precondition(batch == ["first", nil])
        let late = try frames.read(pixels, at: 999_999_999) { _ in preconditionFailure() }
        precondition(late == nil)
        for invalid in [image(width: 1281), image(height: 721), image(width: 63)] {
            frames = MacQRFrames()
            do {
                _ = try frames.read(invalid, at: 0) { _ in preconditionFailure() }
                preconditionFailure()
            } catch QRProblem.unavailable {}
        }
        frames = MacQRFrames()
        do {
            _ = try frames.read(pixels, at: 0) { _ in throw QRProblem.unavailable }
            preconditionFailure()
        } catch QRProblem.unavailable {}
        _ = try frames.read(pixels, at: 250_000_000) { _ in preconditionFailure() }

        // One synthetic QR may fill the empty field. It never dials.
        var state = Session()
        state.phase = .listening
        state.address = "10.77.0.2:7777"
        state.myID = String(repeating: "ab", count: 32)
        let payload = [UInt8](repeating: 1, count: 32) + [10, 77, 0, 1, 30, 97] + [UInt8](repeating: 2, count: 16)
        let ticket = "mm1." + Data(payload).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
        let request = InviteScan(state)!
        var pending: InviteScan? = request
        frames = MacQRFrames()
        let codes = try frames.read(pixels, at: 0) { _ in [ticket] }
        try state.receiveScan(codes!, from: request, pending: &pending)
        precondition(pending == nil && state.pendingInvite == ticket && state.phase == .listening)
        #if MM_SCAN_PIXELS
        let full = image(width: 1280, height: 720)
        render(ticket, onto: full, twice: false)
        frames = MacQRFrames()
        let found = try frames.read(full, at: 0)
        precondition(found == [ticket])
        render(ticket, onto: full, twice: true)
        frames = MacQRFrames()
        let ambiguous = try frames.read(full, at: 0)
        precondition(ambiguous == nil || ambiguous?.count == 2)
        print("A generated video frame decoded. A two-code frame produced no single invite.")
        #endif
    }
}
#endif
