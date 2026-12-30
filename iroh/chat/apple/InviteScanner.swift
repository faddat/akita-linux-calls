// SPDX-License-Identifier: GPL-2.0-only
#if os(iOS) && !targetEnvironment(simulator)
import AVFoundation
import os
import SwiftUI

private enum CameraIssue: String, Error {
    case denied = "Camera access is off. Allow it in Settings or use Import QR image or Paste."
    case restricted = "Camera access is restricted on this device. Import a QR image or paste an invite."
    case missing = "No rear camera is available. Import a QR image or paste an invite."
    case interrupted = "The camera is unavailable. Close this scanner and try again, or paste an invite."
}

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

private enum CameraEvent: Sendable {
    case codes([String?])
    case failure(CameraIssue)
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

// The serial queue owns capture configuration, start/stop and all delegate
// callbacks. Only the preview attachment and immutable event delivery use main.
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

    init(report: @escaping @MainActor @Sendable (CameraEvent?) -> Void) {
        self.report = report
    }

    @MainActor func start(_ preview: AVCaptureVideoPreviewLayer) {
        preview.session = session
        queue.async { self.configure() }
    }

    private func configure() {
        guard !cancelled.withLock({ $0 }) else { return }
        guard let camera = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back)
            else { return finish(.failure(.missing)) }
        guard let input = try? AVCaptureDeviceInput(device: camera), session.canAddInput(input)
            else { return finish(.failure(.interrupted)) }
        session.addInput(input)
        guard session.canAddOutput(output) else { return finish(.failure(.interrupted)) }
        session.addOutput(output)
        guard output.availableMetadataObjectTypes.contains(.qr) else { return finish(.failure(.interrupted)) }
        output.metadataObjectTypes = [.qr]
        output.setMetadataObjectsDelegate(self, queue: queue)
        for name in [AVCaptureSession.runtimeErrorNotification, AVCaptureSession.wasInterruptedNotification] {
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
        DispatchQueue.main.async { self.report(event) }
    }

    func stop(_ detached: @escaping @MainActor @Sendable () -> Void) {
        cancelled.withLock { $0 = true }
        queue.async {
            self.finished = true
            for token in self.observers { NotificationCenter.default.removeObserver(token) }
            self.observers.removeAll()
            self.output.setMetadataObjectsDelegate(nil, queue: nil)
            self.session.stopRunning()
            for output in self.session.outputs { self.session.removeOutput(output) }
            for input in self.session.inputs { self.session.removeInput(input) }
            DispatchQueue.main.async(execute: detached)
        }
    }
}
#endif
