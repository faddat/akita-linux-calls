// SPDX-License-Identifier: GPL-2.0-only
#if (os(iOS) && !targetEnvironment(simulator)) || (os(macOS) && MM_MAC_SCAN)
import AVFoundation
import os
import SwiftUI
#if os(macOS)
import CoreAudio
import VideoToolbox
#endif

private enum CameraIssue: String, Error {
    case denied = "Camera access is off. Allow it in Settings or use Import QR image or Paste."
    case restricted = "Camera access is restricted on this device. Import a QR image or paste an invite."
    #if os(macOS)
    case missing = "Couldn’t identify one available built-in camera. Import a QR image or paste an invite."
    case unsupported = "Camera scanning is unavailable here. Import a QR image or paste an invite."
    case timeout = "Scanning stopped after 30 seconds. Try again with the phone closer or import a QR image."
    #else
    case missing = "No rear camera is available. Import a QR image or paste an invite."
    #endif
    case interrupted = "The camera is unavailable. Close this scanner and try again, or paste an invite."
}

private enum CameraEvent: Sendable {
    case codes([String?])
    case failure(CameraIssue)
}

#if os(iOS)
struct InviteScanner: View {
    @ObservedObject var model: Controller
    let request: InviteScan
    let receive: @MainActor ([String?]) -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scene
    @LocalState private var authorized = false
    @LocalState private var issue: CameraIssue?
    @LocalState private var closed = false

    private var current: Bool { !closed && request.isCurrent(in: model.state) && scene != .background }

    var body: some View {
        VStack(spacing: 18) {
            HStack {
                Label("Scan QR", systemImage: "qrcode.viewfinder").font(.title2.bold())
                Spacer()
                Button("Cancel", action: close).foregroundStyle(Ink.jade).frame(minHeight: 44)
            }
            if let issue {
                Text(issue.rawValue).foregroundStyle(Ink.warm).fixedSize(horizontal: false, vertical: true)
                Spacer()
            } else if current && authorized && scene == .active {
                CameraPreview { event in
                    guard current, scene == .active else { return }
                    switch event {
                    case .codes(let codes):
                        closed = true
                        receive(codes)
                    case .failure(let failure):
                        issue = failure
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 18))
                .accessibilityLabel("Live camera preview")
                Text("Show one invitation code. Review the invite before choosing Connect.")
                    .font(.callout).foregroundStyle(Ink.muted).multilineTextAlignment(.center)
            } else {
                Spacer()
                ProgressView("Preparing camera…")
                Spacer()
            }
        }
        .padding(20).background(Ink.navy).foregroundStyle(.white).preferredColorScheme(.dark)
        .presentationCompactAdaptation(.sheet)
        .privacySensitive()
        .task {
            guard current else { return }
            if AVCaptureDevice.authorizationStatus(for: .video) == .notDetermined {
                _ = await AVCaptureDevice.requestAccess(for: .video)
            }
            // The permission prompt can briefly make this scene inactive.
            guard !Task.isCancelled, current else { return }
            switch AVCaptureDevice.authorizationStatus(for: .video) {
            case .authorized: authorized = true
            case .restricted: issue = .restricted
            default: issue = .denied
            }
        }
        .onChange(of: current) { _, valid in if !valid && !closed { close() } }
        .onDisappear { closed = true }
    }

    private func close() {
        closed = true
        dismiss()
    }
}

private struct CameraPreview: UIViewRepresentable {
    let receive: @MainActor (CameraEvent) -> Void

    func makeUIView(context: Context) -> Preview {
        let view = Preview()
        view.begin(receive)
        return view
    }

    func updateUIView(_ view: Preview, context: Context) {
        view.receive = receive
    }

    static func dismantleUIView(_ view: Preview, coordinator: ()) { view.end() }

    final class Preview: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        private var preview: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
        private var reader: CameraReader?
        var receive: (@MainActor (CameraEvent) -> Void)?

        func begin(_ action: @escaping @MainActor (CameraEvent) -> Void) {
            receive = action
            let source = CameraReader { [weak self] event in
                guard let self, self.reader != nil else { return }
                if let event { self.receive?(event) } else { self.setNeedsLayout() }
            }
            reader = source
            preview.videoGravity = .resizeAspect
            source.start(preview)
        }

        func end() {
            receive = nil
            // Keep the preview attached until the worker has stopped the session.
            reader?.stop { self.preview.session = nil }
            reader = nil
        }

        override func layoutSubviews() {
            super.layoutSubviews()
            guard let windowScene = window?.windowScene, let connection = preview.connection else { return }
            let orientation: UIInterfaceOrientation
            if #available(iOS 26, *) { orientation = windowScene.effectiveGeometry.interfaceOrientation }
            else { orientation = windowScene.interfaceOrientation }
            let angle: CGFloat = switch orientation {
            case .landscapeLeft: 180
            case .landscapeRight: 0
            case .portraitUpsideDown: 270
            default: 90
            }
            if connection.isVideoRotationAngleSupported(angle) { connection.videoRotationAngle = angle }
        }
    }
}
#else
// A Continuity Camera can report itself as a built-in wide-angle device.
// Present one named device for confirmation and verify it again at capture.
// Never follow the system's preferred camera or fall back to another source.
struct MacCameraChoice: Equatable, Sendable {
    let id: String
    let name: String
    let transport: UInt32

    init?(id: String, name: String, transport: UInt32, type: AVCaptureDevice.DeviceType,
          continuity: Bool, available: Bool, videoOnly: Bool) {
        guard available, videoOnly, !continuity, type == .builtInWideAngleCamera,
              transport != kAudioDeviceTransportTypeVirtual,
              !id.isEmpty, (1...128).contains(name.utf8.count),
              !name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              name.rangeOfCharacter(from: .controlCharacters) == nil else { return nil }
        self.id = id
        self.name = name
        self.transport = transport
    }

    static func candidate() -> (choice: Self, camera: AVCaptureDevice)? {
        let devices = AVCaptureDevice.DiscoverySession(deviceTypes: [.builtInWideAngleCamera],
                                                        mediaType: .video, position: .unspecified).devices
        let eligible = devices.compactMap { camera -> (Self, AVCaptureDevice)? in
            guard let choice = Self(id: camera.uniqueID, name: camera.localizedName,
                                    transport: UInt32(bitPattern: camera.transportType), type: camera.deviceType,
                                    continuity: camera.isContinuityCamera,
                                    available: camera.isConnected && !camera.isSuspended,
                                    videoOnly: camera.hasMediaType(.video) && !camera.hasMediaType(.audio)
                                        && !camera.hasMediaType(.muxed)) else { return nil }
            return (choice, camera)
        }
        return eligible.count == 1 ? eligible[0] : nil
    }
}

// The fallback processes one live buffer synchronously. Neither a buffer nor
// its Vision handler survives the callback. An empty frame keeps scanning.
struct MacQRFrames {
    private var last: UInt64?
    private var done = false

    mutating func read(_ pixels: CVPixelBuffer, at now: UInt64,
                       detect: (CVPixelBuffer) throws -> [String?] = scan) throws -> [String?]? {
        guard !done else { return nil }
        if let last, now < last || now - last < 250_000_000 { return nil }
        last = now
        done = true
        guard (64...1280).contains(CVPixelBufferGetWidth(pixels)),
              (64...720).contains(CVPixelBufferGetHeight(pixels)),
              CVPixelBufferGetDataSize(pixels) <= 8 * 1024 * 1024 else { throw QRProblem.unavailable }
        let codes = try detect(pixels)
        done = !codes.isEmpty
        return done ? Array(codes.prefix(2)) : nil
    }

    private static func scan(_ pixels: CVPixelBuffer) throws -> [String?] {
        // Use the same QR-only detector, ambiguity handling and local
        // software decoder as image import. Never encode a video frame.
        var image: CGImage?
        guard VTCreateCGImageFromCVPixelBuffer(pixels, options: nil, imageOut: &image) == noErr,
              let image else { throw QRProblem.unavailable }
        return try InviteQR.barcodes(image)
    }
}

struct InviteScanner: View {
    @ObservedObject var model: Controller
    let request: InviteScan
    let receive: @MainActor ([String?]) -> Void
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scene
    @LocalState private var choice: MacCameraChoice?
    @LocalState private var reader: CameraReader?
    @LocalState private var issue: CameraIssue?
    @LocalState private var closed = false

    private var current: Bool { !closed && request.isCurrent(in: model.state) && scene != .background }

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            HStack {
                Label("Scan QR", systemImage: "qrcode.viewfinder").font(.title2.bold())
                Spacer()
                Button("Cancel", action: close).keyboardShortcut(.cancelAction)
            }
            Spacer(minLength: 0)
            if let issue {
                Image(systemName: "exclamationmark.triangle").font(.largeTitle).foregroundStyle(Ink.warm)
                Text(issue.rawValue).foregroundStyle(Ink.warm).fixedSize(horizontal: false, vertical: true)
            } else if let reader, current, scene == .active {
                CameraPreview(reader: reader, interrupted: close)
                    .frame(width: 416, height: 234).background(.black)
                    .clipShape(RoundedRectangle(cornerRadius: 14))
                    .accessibilityLabel("Live camera preview")
                Text("Hold one invite code up to the camera. Scanning stops after 30 seconds.")
                    .foregroundStyle(Ink.muted)
            } else if let choice {
                Image(systemName: "qrcode").font(.largeTitle).foregroundStyle(Ink.jade)
                Text("Show your phone’s invite QR code. Scanning stays on this Mac. No images are saved.")
                    .foregroundStyle(Ink.muted)
                Button {
                    guard current, scene == .active, NSApp.isActive, reader == nil, issue == nil else { return }
                    reader = CameraReader(confirmed: choice, report: handle)
                } label: {
                    Label {
                        Text(verbatim: "Use \(choice.name)").fixedSize(horizontal: false, vertical: true)
                    } icon: { Image(systemName: "camera") }
                }.buttonStyle(ActionStyle(primary: true))
                Text("Review the invite before choosing Connect.").font(.callout).foregroundStyle(Ink.muted)
            } else {
                ProgressView("Checking camera access…")
            }
            Spacer(minLength: 0)
        }
        .padding(22).frame(width: 460, height: 410, alignment: .leading)
        .background(Ink.navy).foregroundStyle(.white).preferredColorScheme(.dark).privacySensitive()
        .task {
            guard current else { return }
            // A mispackaged prototype must not call TCC without a usage description.
            guard let reason = Bundle.main.object(forInfoDictionaryKey: "NSCameraUsageDescription") as? String,
                  !reason.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                else { issue = .unsupported; return }
            if AVCaptureDevice.authorizationStatus(for: .video) == .notDetermined {
                _ = await AVCaptureDevice.requestAccess(for: .video)
            }
            guard !Task.isCancelled, current else { return }
            switch AVCaptureDevice.authorizationStatus(for: .video) {
            case .authorized:
                let found = await Task.detached { MacCameraChoice.candidate()?.choice }.value
                guard !Task.isCancelled, current else { return }
                if let found { choice = found } else { issue = .missing }
            case .restricted: issue = .restricted
            default: issue = .denied
            }
        }
        .task(id: reader != nil) {
            guard reader != nil else { return }
            do { try await Task.sleep(for: .seconds(30)) } catch { return }
            handle(.failure(.timeout))
        }
        .onChange(of: current) { _, valid in if !valid && !closed { close() } }
        .onChange(of: scene) { _, phase in if phase != .active && reader != nil { close() } }
        .onDisappear { closed = true; stop() }
    }

    private func handle(_ event: CameraEvent?) {
        guard let event, current, reader != nil, scene == .active, NSApp.isActive else { return }
        stop()
        switch event {
        case .failure(let error): issue = error
        case .codes(let batch):
            closed = true
            receive(batch)
        }
    }

    private func stop() {
        reader?.stop {}
        reader = nil
    }

    private func close() {
        closed = true
        stop()
        dismiss()
    }
}

private struct CameraPreview: NSViewRepresentable {
    let reader: CameraReader
    let interrupted: @MainActor () -> Void

    func makeNSView(context: Context) -> Preview { Preview(reader, interrupted: interrupted) }
    func updateNSView(_ view: Preview, context: Context) {}
    static func dismantleNSView(_ view: Preview, coordinator: ()) { view.end() }

    final class Preview: NSView {
        private let preview = AVCaptureVideoPreviewLayer()
        private var reader: CameraReader?
        private let interrupted: @MainActor () -> Void
        private var started = false

        init(_ reader: CameraReader, interrupted: @escaping @MainActor () -> Void) {
            self.reader = reader
            self.interrupted = interrupted
            super.init(frame: .zero)
            wantsLayer = true
            preview.videoGravity = .resizeAspect
            layer?.addSublayer(preview)
        }

        required init?(coder: NSCoder) { nil }

        override func layout() {
            super.layout()
            preview.frame = bounds
        }

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            guard let window else { end(); return }
            let center = NotificationCenter.default
            for name in [NSWindow.didBecomeKeyNotification, NSWindow.didResignKeyNotification,
                         NSWindow.didChangeOcclusionStateNotification] {
                center.addObserver(self, selector: #selector(visibilityChanged(_:)), name: name, object: window)
            }
            center.addObserver(self, selector: #selector(deactivate(_:)), name: NSApplication.willResignActiveNotification,
                               object: nil)
            visibilityChanged(nil)
        }

        @objc private func visibilityChanged(_ notification: Notification?) {
            guard let reader, let window else { return }
            guard NSApp.isActive, window.isKeyWindow, window.occlusionState.contains(.visible) else {
                if started { deactivate(nil) }
                return
            }
            guard !started else { return }
            started = true
            reader.start(preview)
        }

        @objc private func deactivate(_ notification: Notification?) {
            guard reader != nil else { return }
            end()
            interrupted()
        }

        func end() {
            NotificationCenter.default.removeObserver(self)
            reader?.stop { self.preview.session = nil }
            reader = nil
        }
    }
}
#endif

// The serial queue owns capture configuration, start/stop and metadata.
// Mac fallback frames have a separate serial queue so Vision can't delay stop.
// Only the preview attachment and immutable event delivery use main.
private final class CameraReader: NSObject, AVCaptureMetadataOutputObjectsDelegate, @unchecked Sendable {
    // Keep a quick reopen behind shutdown of the preceding camera session.
    private static let captureQueue = DispatchQueue(label: "org.manjaro.mobilechat.qr", qos: .userInitiated)
    private var queue: DispatchQueue { Self.captureQueue }
    private let session = AVCaptureSession()
    private let output = AVCaptureMetadataOutput()
    private let cancelled = OSAllocatedUnfairLock(initialState: false)
    private let report: @MainActor @Sendable (CameraEvent?) -> Void
    private var observers: [NSObjectProtocol] = []
    private var finished = false
    private var released = false

    #if os(macOS)
    private let confirmed: MacCameraChoice
    private var video: AVCaptureVideoDataOutput?
    private static let frameQueue = DispatchQueue(label: "org.manjaro.mobilechat.qr.frames", qos: .userInitiated)
    private var frames = MacQRFrames() // Accessed only by frameQueue.

    init(confirmed: MacCameraChoice, report: @escaping @MainActor @Sendable (CameraEvent?) -> Void) {
        self.confirmed = confirmed
        self.report = report
    }

    private func addVideoFallback() -> Bool {
        guard let preset = [AVCaptureSession.Preset.hd1280x720, .vga640x480].first(where: session.canSetSessionPreset)
            else { return false }
        session.sessionPreset = preset
        let data = AVCaptureVideoDataOutput()
        data.alwaysDiscardsLateVideoFrames = true
        guard session.canAddOutput(data) else { return false }
        session.addOutput(data)
        guard data.availableVideoPixelFormatTypes.contains(kCVPixelFormatType_32BGRA) else { return false }
        data.videoSettings = [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA]
        video = data
        data.setSampleBufferDelegate(self, queue: Self.frameQueue)
        return true
    }
    #else
    init(report: @escaping @MainActor @Sendable (CameraEvent?) -> Void) {
        self.report = report
    }
    #endif

    @MainActor func start(_ preview: AVCaptureVideoPreviewLayer) {
        guard !cancelled.withLock({ $0 }) else { return }
        preview.session = session
        queue.async { self.configure() }
        #if os(macOS)
        // Also enforce the limit off main, independent of SwiftUI updates.
        queue.asyncAfter(deadline: .now() + 30) { [weak self] in self?.finish(.failure(.timeout)) }
        #endif
    }

    private func addQRMetadata() -> Bool {
        guard session.canAddOutput(output) else { return false }
        session.addOutput(output)
        guard output.availableMetadataObjectTypes.contains(.qr) else { return false }
        output.metadataObjectTypes = [.qr]
        output.setMetadataObjectsDelegate(self, queue: queue)
        return true
    }

    private func configure() {
        guard !cancelled.withLock({ $0 }) else { return }
        #if os(macOS)
        guard AVCaptureDevice.authorizationStatus(for: .video) == .authorized else { return finish(.failure(.denied)) }
        guard let (choice, camera) = MacCameraChoice.candidate(), choice == confirmed
            else { return finish(.failure(.missing)) }
        guard !cancelled.withLock({ $0 }) else { return }
        #else
        guard let camera = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back)
            else { return finish(.failure(.missing)) }
        #endif
        guard let input = try? AVCaptureDeviceInput(device: camera), session.canAddInput(input)
            else { return finish(.failure(.interrupted)) }
        session.addInput(input)
        if !addQRMetadata() {
            #if os(macOS)
            if session.outputs.contains(output) { session.removeOutput(output) }
            guard addVideoFallback() else { return finish(.failure(.unsupported)) }
            #else
            return finish(.failure(.interrupted))
            #endif
        }
        #if os(macOS)
        let notifications = [AVCaptureSession.runtimeErrorNotification, AVCaptureSession.wasInterruptedNotification,
                             AVCaptureSession.didStopRunningNotification]
        let unplug = NotificationCenter.default.addObserver(forName: AVCaptureDevice.wasDisconnectedNotification,
                                                            object: camera, queue: nil) { [weak self] _ in
            self?.queue.async { [weak self] in self?.finish(.failure(.interrupted)) }
        }
        observers.append(unplug)
        #else
        let notifications = [AVCaptureSession.runtimeErrorNotification, AVCaptureSession.wasInterruptedNotification]
        #endif
        for name in notifications {
            let token = NotificationCenter.default.addObserver(forName: name, object: session, queue: nil) {
                [weak self] _ in
                self?.queue.async { [weak self] in self?.finish(.failure(.interrupted)) }
            }
            observers.append(token)
        }
        guard !cancelled.withLock({ $0 }) else { return }
        session.startRunning()
        guard session.isRunning else { return finish(.failure(.interrupted)) }
        DispatchQueue.main.async { self.report(nil) }
    }

    func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objects: [AVMetadataObject],
                        from connection: AVCaptureConnection) {
        guard !objects.isEmpty, !finished else { return }
        // Preserve ambiguous or unreadable batches. Never pick the first of two codes.
        let codes = objects.prefix(2).map { object -> String? in
            guard object.type == .qr else { return nil }
            return (object as? AVMetadataMachineReadableCodeObject)?.stringValue
        }
        finish(.codes(codes))
    }

    private func finish(_ event: CameraEvent) {
        guard !finished else { return }
        finished = true
        #if os(macOS)
        // Exit any metadata callback before stopping the session.
        queue.async {
            self.shutdown()
            DispatchQueue.main.async {
                if !self.cancelled.withLock({ $0 }) { self.report(event) }
            }
        }
        #else
        DispatchQueue.main.async { self.report(event) }
        #endif
    }

    private func shutdown() {
        guard !released else { return }
        released = true
        for token in observers { NotificationCenter.default.removeObserver(token) }
        observers.removeAll()
        output.setMetadataObjectsDelegate(nil, queue: nil)
        #if os(macOS)
        video?.setSampleBufferDelegate(nil, queue: nil)
        video = nil
        #endif
        session.stopRunning()
        for output in session.outputs { session.removeOutput(output) }
        for input in session.inputs { session.removeInput(input) }
    }

    func stop(_ detached: @escaping @MainActor @Sendable () -> Void) {
        cancelled.withLock { $0 = true }
        queue.async {
            self.finished = true
            self.shutdown()
            DispatchQueue.main.async(execute: detached)
        }
    }
}

#if os(macOS)
extension CameraReader: AVCaptureVideoDataOutputSampleBufferDelegate {
    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer,
                       from connection: AVCaptureConnection) {
        guard !cancelled.withLock({ $0 }) else { return }
        autoreleasepool {
            let event: CameraEvent
            do {
                guard let pixels = CMSampleBufferGetImageBuffer(sampleBuffer),
                      let codes = try frames.read(pixels, at: DispatchTime.now().uptimeNanoseconds) else { return }
                event = .codes(codes)
            } catch {
                event = .failure(.unsupported)
            }
            queue.async { self.finish(event) }
        }
    }
}
#endif
#endif
