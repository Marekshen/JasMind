import AVFoundation
import SwiftData
import SwiftUI

struct SettingsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.modelContext) private var context
    @Environment(\.dismiss) private var dismiss

    @State private var scanning = false
    @State private var pairError: String?
    @State private var confirmUnpair = false

    var body: some View {
        NavigationStack {
            Form {
                if let config = model.config {
                    Section("家裡的電腦") {
                        LabeledContent("使用者", value: model.serverInfo?.user ?? "—")
                        LabeledContent("伺服器", value: URL(string: config.url)?.host() ?? config.url)
                        LabeledContent("最後同步") {
                            if let last = model.lastSync {
                                Text(last, format: .relative(presentation: .named))
                            } else {
                                Text("尚未同步")
                            }
                        }
                        if let error = model.lastError {
                            Text(error).font(.footnote).foregroundStyle(.red)
                        }
                        Button {
                            Task { await model.refreshAll(context: context) }
                        } label: {
                            HStack {
                                Text("立即同步")
                                if model.isSyncing { Spacer(); ProgressView() }
                            }
                        }
                        .disabled(model.isSyncing)
                    }
                    if let info = model.serverInfo {
                        Section {
                            LabeledContent("整理單則筆記", value: engineName(info.engines["extract"]))
                            LabeledContent("撰寫主題與洞察", value: engineName(info.engines["theme"]))
                            LabeledContent("本機模型", value: info.ollama ? "運作中" : "未啟動")
                        } header: {
                            Text("AI 引擎")
                        } footer: {
                            Text(info.engines.values.contains("claude")
                                 ? "使用 Claude 時，筆記內容會送到 Anthropic 處理。只用本機模型時，資料不會離開家裡的電腦。"
                                 : "目前只用本機模型，資料不會離開家裡的電腦。")
                        }
                    }
                    Section {
                        Button("解除配對", role: .destructive) { confirmUnpair = true }
                    } footer: {
                        Text("解除配對不會刪除手機上的筆記。")
                    }
                } else {
                    Section {
                        Button {
                            scanning = true
                        } label: {
                            Label("掃描配對 QR code", systemImage: "qrcode.viewfinder")
                        }
                        Button {
                            if let text = UIPasteboard.general.string { handle(text) }
                        } label: {
                            Label("從剪貼簿貼上配對資料", systemImage: "doc.on.clipboard")
                        }
                        if let pairError {
                            Text(pairError).font(.footnote).foregroundStyle(.red)
                        }
                    } footer: {
                        Text("在家裡的電腦執行 jasmind pair，畫面會出現 QR code。配對後筆記會備份到電腦，並由 AI 整理。沒有配對也可以照常記錄。")
                    }
                }
                Section {
                    LabeledContent("版本", value: Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "")
                }
            }
            .navigationTitle("設定")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { dismiss() }
                }
            }
            .sheet(isPresented: $scanning) {
                ScannerSheet { text in
                    scanning = false
                    handle(text)
                }
            }
            .confirmationDialog("解除配對？", isPresented: $confirmUnpair, titleVisibility: .visible) {
                Button("解除配對", role: .destructive) { model.unpair() }
            }
            .task {
                if model.isPaired && model.serverInfo == nil {
                    await model.refreshAll(context: context)
                }
            }
        }
    }

    private func handle(_ text: String) {
        guard let config = PairingConfig.parse(text) else {
            pairError = "這不是 JasMind 的配對資料"
            return
        }
        pairError = nil
        Task { await model.pair(config, context: context) }
    }

    private func engineName(_ engine: String?) -> String {
        switch engine {
        case "claude": "Claude"
        case "ollama": "本機模型"
        default: "—"
        }
    }
}

private struct ScannerSheet: View {
    let onFound: (String) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var denied = false

    var body: some View {
        NavigationStack {
            Group {
                if denied {
                    ContentUnavailableView("無法使用相機", systemImage: "camera.fill",
                                           description: Text("請到「設定 → JasMind」開啟相機權限。"))
                } else {
                    QRScannerView(onFound: onFound)
                        .ignoresSafeArea()
                }
            }
            .navigationTitle("掃描配對")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("取消") { dismiss() }
                }
            }
            .task {
                switch AVCaptureDevice.authorizationStatus(for: .video) {
                case .authorized: break
                case .notDetermined: denied = !(await AVCaptureDevice.requestAccess(for: .video))
                default: denied = true
                }
            }
        }
    }
}

struct QRScannerView: UIViewControllerRepresentable {
    let onFound: (String) -> Void

    func makeUIViewController(context: Context) -> ScannerController {
        let controller = ScannerController()
        controller.onFound = onFound
        return controller
    }

    func updateUIViewController(_ controller: ScannerController, context: Context) {}
}

final class ScannerController: UIViewController, AVCaptureMetadataOutputObjectsDelegate {
    var onFound: ((String) -> Void)?
    private let session = AVCaptureSession()
    private var preview: AVCaptureVideoPreviewLayer?
    private var found = false

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = .black
        guard let device = AVCaptureDevice.default(for: .video),
              let input = try? AVCaptureDeviceInput(device: device),
              session.canAddInput(input) else { return }
        session.addInput(input)
        let output = AVCaptureMetadataOutput()
        guard session.canAddOutput(output) else { return }
        session.addOutput(output)
        output.setMetadataObjectsDelegate(self, queue: .main)
        output.metadataObjectTypes = [.qr]
        let layer = AVCaptureVideoPreviewLayer(session: session)
        layer.videoGravity = .resizeAspectFill
        layer.frame = view.bounds
        view.layer.addSublayer(layer)
        preview = layer
        let session = self.session
        DispatchQueue.global(qos: .userInitiated).async { session.startRunning() }
    }

    override func viewDidLayoutSubviews() {
        super.viewDidLayoutSubviews()
        preview?.frame = view.bounds
    }

    override func viewWillDisappear(_ animated: Bool) {
        super.viewWillDisappear(animated)
        let session = self.session
        DispatchQueue.global(qos: .userInitiated).async { session.stopRunning() }
    }

    func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput metadataObjects: [AVMetadataObject],
                        from connection: AVCaptureConnection) {
        guard !found,
              let object = metadataObjects.first as? AVMetadataMachineReadableCodeObject,
              let value = object.stringValue else { return }
        found = true
        UINotificationFeedbackGenerator().notificationOccurred(.success)
        onFound?(value)
    }
}
