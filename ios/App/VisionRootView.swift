import SwiftUI
import Photos
import UniformTypeIdentifiers
import UIKit
import UserNotifications

private struct ExportItem: Identifiable {
    let id = UUID()
    let url: URL
    var record: DownloadRecord?
}

struct VisionRootView: View {
    @StateObject private var vision = VisionWebModel()
    @StateObject private var vortex = VisionWebModel(isVortex: true)
    @State private var inVortex = false
    @ObservedObject private var accountNotifications = AccountNotifications.shared
    @ObservedObject private var notificationRoute = DownloadNotificationRoute.shared
    private var web: VisionWebModel { inVortex ? vortex : vision }
    private let cacheTimer = Timer.publish(every: 300, on: .main, in: .common).autoconnect()
    @ObservedObject private var downloads = DownloadManager.shared
    @Environment(\.scenePhase) private var scenePhase
    @State private var export: ExportItem?
    @State private var offered = Set<String>()
    @State private var urlText = ""
    @State private var selection = DownloadSelection.automatic
    @AppStorage("vortexVideoFormat", store: UserDefaults(suiteName: AppConfiguration.appGroupIdentifier)) private var videoFormat = "mp4"
    private let green = Color(red: 0.83, green: 0.94, blue: 0.67)

    private var workspace: some View {
        ZStack {
            if let check = web.instagram {
                PostBrowser(model: check.model).id(check.model.post.id)
                    .allowsHitTesting(false).accessibilityHidden(true)
            }
            Color(red: 0.06, green: 0.08, blue: 0.07).ignoresSafeArea()
            // The original website owns the logo, left menus, account UI and
            // Vision/Venture/Vortex navigation. No replacement native tab bar.
            // Both documents remain mounted; returning to the board preserves
            // its live JavaScript, drafts, scroll position and running uploads.
            VisionWebView(model: vision)
                .opacity(inVortex || web.showingDownloads ? 0 : 1)
                .allowsHitTesting(!inVortex && !web.showingDownloads)
                .accessibilityHidden(inVortex || web.showingDownloads)
            VisionWebView(model: vortex)
                .opacity(inVortex && !web.showingDownloads ? 1 : 0)
                .allowsHitTesting(inVortex && !web.showingDownloads)
                .accessibilityHidden(!inVortex || web.showingDownloads)
            if web.showingDownloads {
                NavigationStack {
                    downloadsView
                        .navigationTitle("Downloads")
                        .navigationBarTitleDisplayMode(.inline)
                        .toolbar {
                            ToolbarItem(placement: .topBarLeading) {
                                Button { web.showingDownloads = false } label: { Label("Back to workspace", systemImage: "chevron.left") }
                            }
                            ToolbarItem(placement: .topBarTrailing) {
                                Button { web.showingSettings = true } label: { Image(systemName: "gearshape") }.accessibilityLabel("iPhone download settings")
                            }
                        }
                }
            } else if let failure = web.loadFailure {
                connectionFailure(failure)
            } else if web.loading {
                VStack {
                    HStack(spacing: 10) {
                        ProgressView().tint(green)
                        Text("Loading Vision…").font(.footnote)
                    }.padding(12).background(.ultraThinMaterial, in: Capsule())
                    Spacer()
                }.padding(.top, 6).allowsHitTesting(false)
            }
        }
        .overlay(alignment: .bottom) {
            if let check = web.instagram {
                InstagramRecoveryBar(model: check.model, record: check.record) { result in
                    guard web.instagram?.model === check.model else { return }
                    web.endInstagramCheck(result)
                }.id(check.model.post.id)
            }
        }
        .tint(green)
    }

    private var workspaceWithSheets: some View {
        workspace
        .task {
            #if DEBUG
            // Keep a hosted WebKit test's scene active and free of system
            // permission alerts or a competing workspace load.
            if NSClassFromString("XCTestCase") != nil { return }
            #endif
            vision.navigateWorkspace = switchWorkspace
            vortex.navigateWorkspace = switchWorkspace
            updateRecoveryActivity()
            vision.start()
            _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])
            openCompletedDownload()
            while !Task.isCancelled {
                if scenePhase == .active { await accountNotifications.refresh() }
                do { try await Task.sleep(nanoseconds: 30_000_000_000) } catch { break }
            }
        }
        .alert("Account Upgrade", isPresented: $accountNotifications.openApproval) {
            Button("OK", role: .cancel) { }
        } message: { Text(accountNotifications.approvalMessage) }
        .onChange(of: notificationRoute.recordID) { _, _ in openCompletedDownload() }
        .onReceive(cacheTimer) { _ in
            if scenePhase == .active { Task { await WorkspaceCache.shared.checkForUpdates() } }
        }
        .sheet(isPresented: Binding(get: { web.showingSettings }, set: { web.showingSettings = $0 })) { settingsView }
        .sheet(item: Binding(get: { web.privatePost }, set: { web.privatePost = $0 })) { post in
            MetaViewer(post: post)
        }
        .sheet(item: $export, onDismiss: { Task { @MainActor in offerAudioExport() } }) { item in
            FilesExporter(url: item.url) { saved in
                if saved, let record = item.record { Task { await downloads.markExported(record) } }
                export = nil
            }
        }
        .alert("Vision", isPresented: Binding(get: { web.errorMessage != nil || downloads.errorMessage != nil }, set: { if !$0 { web.errorMessage = nil; downloads.errorMessage = nil } })) {
            Button("OK") { web.errorMessage = nil; downloads.errorMessage = nil }
        } message: { Text(web.errorMessage ?? downloads.errorMessage ?? "") }
    }

    var body: some View {
        workspaceWithSheets
        .onChange(of: downloads.records) { _, _ in offerAudioExport() }
        .onChange(of: downloads.instagramRetries) { _, _ in checkNextInstagramPost() }
        .onChange(of: web.instagram?.model.post.id) { _, _ in checkNextInstagramPost() }
        .onChange(of: web.privatePost?.id) { _, _ in checkNextInstagramPost() }
        .onChange(of: web.showingSettings) { _, _ in checkNextInstagramPost() }
        .onChange(of: export?.id) { _, _ in checkNextInstagramPost() }
        .onChange(of: web.exportURL) { _, url in if let url { export = ExportItem(url: url); web.exportURL = nil } }
        .onChange(of: web.email) { _, _ in urlText = "" }
        .onChange(of: inVortex) { _, _ in updateRecoveryActivity() }
        .onChange(of: scenePhase) { _, phase in
            updateRecoveryActivity()
            if phase == .active {
                Task { await WorkspaceCache.shared.checkForUpdates(force: true) }
                Task { await accountNotifications.refresh() }
                Task { await downloads.refresh(); offerAudioExport() }
            }
        }
        .onOpenURL(perform: handleDownloadURL)
        .onReceive(NotificationCenter.default.publisher(for: Notification.Name("VisionOpenDownloads"))) { _ in web.openDownloads() }
    }

    private func handleDownloadURL(_ url: URL) {
        guard let scheme = url.scheme, scheme == "visionapp" || scheme == "visioncompanion",
              url.host == "downloads" else { return }
        if let uid = NativeSession.currentUID, let post = MetaPost.handoff(url, uid: uid) {
            urlText = post.url.absoluteString
        }
        web.openDownloads()
    }

    private func openCompletedDownload() {
        guard let id = notificationRoute.recordID,
              let record = try? DownloadStore.shared.record(id: id), record.uid == NativeSession.currentUID else { return }
        notificationRoute.recordID = nil
        if record.savedAssetIdentifier != nil, let photos = URL(string: "photos-redirect://") {
            // Best-effort app launch; iOS does not provide a public per-asset
            // Photos deep link. Keep the local file available on failure.
            UIApplication.shared.open(photos, options: [:]) { opened in
                if !opened { Task { @MainActor in web.openDownloads() } }
            }
        } else if record.mode == .video { web.openDownloads() }
        else if record.canExport { offer(record) }
        else { web.openDownloads() }
    }

    private func updateRecoveryActivity() {
        vision.setRecoveryActive(scenePhase == .active && !inVortex)
        vortex.setRecoveryActive(scenePhase == .active && inVortex)
        checkNextInstagramPost()
    }

    private func checkNextInstagramPost() {
        guard scenePhase == .active, web.instagram == nil, web.privatePost == nil,
              !web.showingSettings, export == nil, let item = downloads.instagramRetries.first,
              let post = InstagramRecovery.candidate(item, uid: NativeSession.currentUID) else { return }
        web.startInstagramCheck(post, record: item)
    }

    private func switchWorkspace(_ url: URL) {
        let targetVortex = AppConfiguration.isVortexPage(url)
        if web.instagram?.record != nil || web.instagram?.model.busy == true || web.instagram?.model.saveResult != nil { return }
        web.endInstagramCheck()
        web.webView.evaluateJavaScript("document.querySelectorAll('video,audio').forEach(media => media.pause());", completionHandler: nil)
        inVortex = targetVortex
        (targetVortex ? vortex : vision).selectWorkspace(url)
    }

    private func connectionFailure(_ message: String) -> some View {
        VStack(spacing: 18) {
            Image(systemName: "wifi.exclamationmark").font(.largeTitle).foregroundStyle(green)
            Text("Vision couldn't load").font(.title2.bold())
            Text(message).font(.subheadline).foregroundStyle(.secondary).multilineTextAlignment(.center)
            Button("Retry") { web.reloadWorkspace() }.buttonStyle(.borderedProminent)
            Button("Open website") { web.openWebsite() }
            Button("iPhone downloads") { web.openDownloads() }
        }
        .padding(28).frame(maxWidth: 440)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color(red: 0.06, green: 0.08, blue: 0.07))
    }

    private var downloadsView: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                VStack(alignment: .leading, spacing: 8) {
                    Text("Vortex Downloads").font(.title.bold())
                    Text("Share a media link to Vortex from another app, or paste it here.").foregroundStyle(.secondary)
                }
                if web.email.isEmpty {
                    Button("Continue with Google") { web.showingDownloads = false; Task { await web.signIn() } }.buttonStyle(.borderedProminent)
                    Text("You can also sign in with your existing email and password in Vision.").font(.footnote).foregroundStyle(.secondary)
                } else {
                    VStack(spacing: 12) {
                        TextField("Paste a media URL", text: $urlText, axis: .vertical).keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled().padding(13).background(.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 12))
                        HStack {
                            Picker("Media", selection: $selection) { ForEach(DownloadSelection.allCases) { Text($0.label).tag($0) } }.pickerStyle(.menu)
                            Spacer()
                            Text("Balanced · " + videoFormat.uppercased()).font(.caption).foregroundStyle(.secondary)
                            Button("Download") {
                                let urls = SharedLinks.extract(from: urlText)
                                guard !urls.isEmpty else { downloads.errorMessage = "Paste an HTTP or HTTPS media link."; return }
                                urlText = ""
                                Task { await downloads.enqueue(urls: urls, mode: selection, videoFormat: videoFormat) }
                            }.buttonStyle(.borderedProminent).disabled(urlText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                        }
                    }
                    if let uid = NativeSession.currentUID,
                       let post = MetaPost(urlText.trimmingCharacters(in: .whitespacesAndNewlines), uid: uid) {
                        Button {
                            urlText = ""
                            web.privatePost = post
                        } label: {
                            Label("Open \(post.provider) privately", systemImage: "lock.shield")
                        }
                        Text("Sign in and play the video on this iPhone without sending this link to FUPCJ Server.")
                            .font(.footnote).foregroundStyle(.secondary)
                    }
                    if PHPhotoLibrary.authorizationStatus(for: .addOnly) == .notDetermined {
                        Button { Task { await downloads.requestPhotoAccess() } } label: { Label("Enable automatic video saving to Photos", systemImage: "photo.badge.plus") }.font(.subheadline)
                    }
                }
                let items = downloads.records.filter { $0.uid == NativeSession.currentUID }
                if items.isEmpty {
                    ContentUnavailableView("Your downloads appear here", systemImage: "tray.and.arrow.down", description: Text("FUPCJ Server prepares each file. iOS then transfers it in the background. Open Vision to start Dynamic Island progress or choose an audio destination."))
                } else {
                    ForEach(items.sorted { $0.createdAt > $1.createdAt }) { record in downloadRow(record) }
                }
            }.padding(20)
        }.refreshable { await downloads.refresh() }
    }

    private func downloadRow(_ record: DownloadRecord) -> some View {
        let recovering = downloads.instagramRetries.contains { $0.requestID == record.requestID }
        return VStack(alignment: .leading, spacing: 10) {
            HStack(alignment: .top) {
                Image(systemName: record.mode == .audio ? "waveform" : "film").foregroundStyle(green).padding(.top, 3)
                VStack(alignment: .leading, spacing: 5) {
                    Text(record.title).font(.headline).lineLimit(2)
                    Text(recovering ? "Checking Instagram on this iPhone…" : record.phase)
                        .font(.subheadline).foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
                if record.status == .saved { Image(systemName: "checkmark.circle.fill").foregroundStyle(green) }
            }
            if record.status.isActive {
                if let progress = record.progress { ProgressView(value: progress).tint(green); Text("\(Int(progress * 100))% · " + record.phase).font(.caption).foregroundStyle(.secondary) }
                else { ProgressView().tint(green) }
            }
            if let error = record.notificationError { Text(error).font(.footnote).foregroundStyle(.orange) }
            if !recovering, let error = record.lastError { Text(error).font(.footnote).foregroundStyle(.orange) }
            if !recovering, record.status == .failed, let post = MetaPost(record.sourceURL, uid: record.uid) {
                Button { web.privatePost = post } label: {
                    Label("Open \(post.provider) privately", systemImage: "lock.shield")
                }.buttonStyle(.bordered)
            }
            HStack {
                if record.canExport {
                    if record.isLocalVideo, record.savedAssetIdentifier == nil {
                        switch PHPhotoLibrary.authorizationStatus(for: .addOnly) {
                        case .denied:
                            if let url = URL(string: UIApplication.openSettingsURLString) {
                                Link("Allow Photos in Settings", destination: url).buttonStyle(.borderedProminent)
                            }
                        case .restricted:
                            Text("Photos access is restricted on this device.").foregroundStyle(.secondary)
                        default:
                            Button("Save to Photos") { Task { await downloads.requestPhotoAccess(); await downloads.saveToPhotos(record) } }.buttonStyle(.borderedProminent)
                        }
                    }
                    Button("Save to Files…") { offer(record) }.buttonStyle(.bordered)
                }
                if !recovering && record.canRetry { Button("Retry") { Task { await downloads.retry(record) } }.buttonStyle(.bordered) }
                if record.status.isActive { Button("Cancel", role: .destructive) { Task { await downloads.cancel(record) } }.buttonStyle(.borderless) }
                Spacer(minLength: 0)
                if !recovering && record.status.isTerminal { Button { Task { await downloads.remove(record) } } label: { Image(systemName: "trash") }.accessibilityLabel("Remove local copy") }
            }.font(.caption)
        }.padding(16).background(.white.opacity(0.045), in: RoundedRectangle(cornerRadius: 18))
    }

    private var settingsView: some View {
        NavigationStack {
            Form {
                Section("Your account") {
                    if web.email.isEmpty {
                        Button("Continue with Google") { web.showingSettings = false; web.showingDownloads = false; Task { await web.signIn() } }
                    } else {
                        Text(web.email)
                        Button("Sign out", role: .destructive) { web.showingSettings = false; Task { await web.signOut() } }
                    }
                    Text("Vision, Venture, and Vortex use the same account and saved FUPCJ Server projects.").font(.footnote).foregroundStyle(.secondary)
                }
                Section("Workspace") {
                    Button("Reload workspace") { web.showingSettings = false; web.showingDownloads = false; web.reloadWorkspace() }
                    Button("Open website in Safari") { web.openWebsite() }
                }
                Section("Shared links") {
                    Picker("Video format", selection: $videoFormat) { Text("MP4").tag("mp4"); Text("MOV").tag("mov") }
                    Text("Balanced video quality. Audio links use M4A and ask where to save in Files when you open Vision.").font(.footnote).foregroundStyle(.secondary)
                    switch PHPhotoLibrary.authorizationStatus(for: .addOnly) {
                    case .notDetermined:
                        Button("Enable Photos saving") { Task { await downloads.requestPhotoAccess() } }
                    case .authorized, .limited:
                        Label("Videos save automatically to Photos", systemImage: "checkmark.circle")
                    default:
                        Text("To save videos automatically, allow Vision to add to Photos in iOS Settings.")
                    }
                    Button("Open iOS app settings") { if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) } }
                }
                Section("Progress") {
                    Text(AppConfiguration.pushEnabled ? "Server Live Activity updates require the matching Apple push configuration on FUPCJ Server." : "Open Vision after sharing to start a Live Activity. With free signing, background progress can become stale until iOS allows the app to update it.")
                        .font(.footnote).foregroundStyle(.secondary)
                    Text("A share starts server processing and a background transfer. Avoid force-quitting Vision while files transfer. Audio destination choices open when the app is visible.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("iPhone settings")
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { web.showingSettings = false } } }
        }
    }

    private func offer(_ record: DownloadRecord) {
        do { offered.insert(record.id); export = ExportItem(url: try downloads.exportURL(for: record), record: record) }
        catch { downloads.errorMessage = error.localizedDescription }
    }
    private func offerAudioExport() {
        guard scenePhase == .active, export == nil, !web.showingSettings, web.privatePost == nil, web.instagram == nil else { return }
        if let item = downloads.records.first(where: { $0.uid == NativeSession.currentUID && $0.status == .ready && $0.mode == .audio && $0.canExport && !offered.contains($0.id) }) { offer(item) }
    }
}

struct FilesExporter: UIViewControllerRepresentable {
    let url: URL
    let completion: (Bool) -> Void
    func makeCoordinator() -> Coordinator { Coordinator(completion: completion) }
    func makeUIViewController(context: Context) -> UIDocumentPickerViewController {
        let controller = UIDocumentPickerViewController(forExporting: [url], asCopy: true)
        controller.delegate = context.coordinator
        return controller
    }
    func updateUIViewController(_ uiViewController: UIDocumentPickerViewController, context: Context) {}
    final class Coordinator: NSObject, UIDocumentPickerDelegate {
        let completion: (Bool) -> Void
        init(completion: @escaping (Bool) -> Void) { self.completion = completion }
        func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) { completion(!urls.isEmpty) }
        func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) { completion(false) }
    }
}
