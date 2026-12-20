import SwiftUI
import AVFoundation

/// A camera-only QR reader. The caller validates the payload before using it.
/// No still photos, video frames or decoded strings are written to disk.
struct QRScanner: View {
    @Environment(\.dismiss) private var dismiss
    @Environment(\.openURL) private var openURL
    @Environment(\.scenePhase) private var phase
    @State private var status = AVCaptureDevice.authorizationStatus(for: .video)
    @State private var unavailable = false
    @State private var finished = false
    let onCode: (String) -> Void

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            if unavailable {
                message(wording("Camera unavailable. Close other camera apps and try again.",
                                "相机暂时不可用。请关闭其他使用相机的应用后重试。"))
            } else if status == .authorized {
                if phase == .active && !finished {
                    CameraPreview(scanned: { payload in
                        guard !finished else { return }
                        finished = true
                        onCode(payload)
                        dismiss()
                    }, failed: { unavailable = true })
                    .ignoresSafeArea()
                    .accessibilityHidden(true)
                }
                GeometryReader { space in
                    let side = min(space.size.width * 0.72, space.size.height * 0.64, 340)
                    RoundedRectangle(cornerRadius: 20)
                        .strokeBorder(.white, lineWidth: 3)
                        .shadow(radius: 4)
                        .frame(width: side, height: side)
                        .position(x: space.size.width / 2, y: space.size.height / 2)
                        .accessibilityHidden(true)
                }
            } else if status == .notDetermined {
                ProgressView().tint(.white)
            } else {
                VStack(spacing: 20) {
                    message(wording("Allow camera access to scan your computer’s code.",
                                    "请允许访问相机，以扫描电脑上的二维码。"))
                    if status == .denied, let url = URL(string: UIApplication.openSettingsURLString) {
                        Button(wording("Open Settings", "打开设置")) { openURL(url) }
                            .buttonStyle(.borderedProminent).tint(.indigo)
                    }
                }
            }
            VStack {
                HStack {
                    Button(wording("Cancel", "取消")) { finished = true; dismiss() }
                        .font(.headline).padding(.horizontal, 16).frame(minHeight: 48)
                        .background(Color.black.opacity(0.72), in: Capsule())
                    Spacer()
                }
                Spacer()
                if status == .authorized && !unavailable {
                    Text(wording("Scan the code shown by DeskMemory on your computer.",
                                 "请扫描电脑上 DeskMemory 显示的二维码。"))
                        .font(.callout.weight(.medium)).multilineTextAlignment(.center)
                        .padding(14).background(Color.black.opacity(0.72), in: RoundedRectangle(cornerRadius: 14))
                }
            }.padding(.horizontal, 18)
        }
        .foregroundStyle(.white).tint(.white)
        .task {
            if status == .notDetermined {
                _ = await AVCaptureDevice.requestAccess(for: .video)
                status = AVCaptureDevice.authorizationStatus(for: .video)
            }
        }
        .onChange(of: phase) { _, newPhase in
            if newPhase == .active { status = AVCaptureDevice.authorizationStatus(for: .video) }
        }
    }

    private func message(_ text: String) -> some View {
        Label(text, systemImage: "camera.fill")
            .multilineTextAlignment(.center).padding(.horizontal, 32)
    }
}

private struct CameraPreview: UIViewRepresentable {
    let scanned: (String) -> Void
    let failed: () -> Void

    final class Preview: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var videoLayer: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }

        override func layoutSubviews() {
            super.layoutSubviews()
            guard let connection = videoLayer.connection else { return }
            let angle: CGFloat
            switch window?.windowScene?.interfaceOrientation {
            case .landscapeRight: angle = 0
            case .landscapeLeft: angle = 180
            case .portraitUpsideDown: angle = 270
            default: angle = 90
            }
            if connection.isVideoRotationAngleSupported(angle) {
                connection.videoRotationAngle = angle
            }
        }
    }

    final class Coordinator: NSObject, AVCaptureMetadataOutputObjectsDelegate {
        let session = AVCaptureSession()
        private let queue = DispatchQueue(label: "com.mydeskmemory.qr")
        // Metadata callbacks and cancellation are both delivered on the main queue.
        private var handler: CameraPreview?
        init(_ handler: CameraPreview) { self.handler = handler }

        func start(_ preview: Preview) {
            queue.async { [self] in
                guard configure() else {
                    DispatchQueue.main.async { [self] in handler?.failed() }
                    return
                }
                session.startRunning()
                let running = session.isRunning
                DispatchQueue.main.async { [self, weak preview] in
                    if !running { handler?.failed() }
                    preview?.setNeedsLayout()
                }
            }
        }

        private func configure() -> Bool {
            session.beginConfiguration()
            defer { session.commitConfiguration() }
            guard let camera = AVCaptureDevice.default(.builtInWideAngleCamera, for: .video, position: .back),
                  let input = try? AVCaptureDeviceInput(device: camera),
                  session.canAddInput(input) else { return false }
            session.addInput(input)
            let output = AVCaptureMetadataOutput()
            guard session.canAddOutput(output) else { return false }
            session.addOutput(output)
            guard output.availableMetadataObjectTypes.contains(.qr) else { return false }
            output.setMetadataObjectsDelegate(self, queue: .main)
            output.metadataObjectTypes = [.qr]
            return true
        }

        func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput metadataObjects: [AVMetadataObject],
                            from connection: AVCaptureConnection) {
            guard let code = metadataObjects.first as? AVMetadataMachineReadableCodeObject,
                  let text = code.stringValue, !text.isEmpty else { return }
            let receive = handler?.scanned
            handler = nil
            receive?(text)
        }

        func stop() {
            handler = nil
            queue.async { [self] in if session.isRunning { session.stopRunning() } }
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> Preview {
        let preview = Preview()
        preview.videoLayer.videoGravity = .resizeAspectFill
        preview.videoLayer.session = context.coordinator.session
        context.coordinator.start(preview)
        return preview
    }

    func updateUIView(_ view: Preview, context: Context) {}
    static func dismantleUIView(_ view: Preview, coordinator: Coordinator) { coordinator.stop() }
}
