import SwiftUI
import WebKit
import AVFoundation

/// Separate browser and data store. No Vision user scripts, message handlers,
/// credentials, or server request adapters are installed in this view.
@MainActor
final class MetaViewerModel: NSObject, ObservableObject, WKNavigationDelegate, WKDownloadDelegate {
    struct Video: Equatable {
        let url: URL
        let duration: Double
        let width: Int
        let height: Int
    }
    struct Export: Identifiable { let id = UUID(); let url: URL }

    let post: MetaPost
    let browser: WKWebView
    @Published private(set) var host: String
    @Published private(set) var video: Video?
    @Published private(set) var status = "Sign in on the website if asked, then play the video."
    @Published private(set) var busy = false
    @Published private(set) var error: String?
    @Published var export: Export?
    @Published private(set) var saveResult: VideoPhotos.Result?
    @Published private(set) var savingToPhotos = false

    var onPhotoSaved: ((String) -> Void)?
    private var current: WKDownload?
    private var destination: URL?
    private var generation = 0
    private var closed = false
    private var committed = false
    private var probing = false
    private var expectedSize: Int64 = -1
    private var expectedDuration: Double = 0
    private let automatic: Bool
    private var continued = false
    private var triedPlayback = false
    private var checkUntil = Date.distantPast

    init(post: MetaPost, automatic: Bool = false) {
        self.post = post
        self.automatic = automatic
        host = post.url.host ?? post.provider
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.allowsInlineMediaPlayback = true
        // Permit inline, muted playback after Instagram's web choice. Never
        // grant autoplay with sound in the background viewer.
        config.mediaTypesRequiringUserActionForPlayback = post.provider == "Instagram" ? .audio : .all
        if automatic { config.defaultWebpagePreferences.preferredContentMode = .mobile }
        browser = WKWebView(frame: .zero, configuration: config)
        super.init()
        browser.navigationDelegate = self
        browser.allowsBackForwardNavigationGestures = true
    }

    func openPost() {
        guard !busy, !closed else { return }
        continued = false
        triedPlayback = false
        checkUntil = Date().addingTimeInterval(12)
        error = nil
        browser.load(URLRequest(url: post.url))
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if action.targetFrame?.isMainFrame == false { decisionHandler(.allow); return }
        guard !closed, MetaPost.browserHost(action.request.url) != nil,
              !automatic || post.matchesInstagramPost(action.request.url) else {
            decisionHandler(.cancel)
            error = "This viewer only opens Facebook and Instagram. Return to the post to continue."
            return
        }
        if action.targetFrame == nil {
            decisionHandler(.cancel)
            if action.navigationType == .linkActivated { webView.load(action.request) }
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        let allowed = MetaPost.browserHost(response.response.url) != nil && (!automatic || post.matchesInstagramPost(response.response.url))
        decisionHandler(!response.isForMainFrame || allowed ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        committed = false
        video = nil
        error = nil
        if !busy { status = "Opening the post…" }
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        guard let value = MetaPost.browserHost(webView.url) else { return }
        host = value
        committed = true
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError failure: Error) {
        if (failure as NSError).code != NSURLErrorCancelled { pageFailed() }
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError failure: Error) {
        if (failure as NSError).code != NSURLErrorCancelled { pageFailed() }
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { pageFailed() }

    private func pageFailed() {
        committed = false
        video = nil
        error = "The post could not load. Reopen it or use the original app."
    }

    private func inspect() async -> Video? {
        guard committed, let page = browser.url, MetaPost.browserHost(page) != nil else { return nil }
        let samePost = post.matchesInstagramPost(page)
        guard !automatic || samePost else { return nil }
        let value: Any?
        if automatic {
            value = try? await browser.callAsyncJavaScript("""
                if (location.href !== page || document.querySelector('input[type=password],input[autocomplete="one-time-code"]'))
                    return {state:'restricted'};
                const result = \(MetaPlayback.inspect);
                if (result.state === 'ready')
                    result.canonical = document.querySelector('meta[property="og:url"]')?.content || '';
                return result;
                """, arguments: ["page":page.absoluteString], in: nil, contentWorld: .defaultClient)
        } else {
            value = try? await browser.evaluateJavaScript(MetaPlayback.inspect, in: nil, contentWorld: .defaultClient)
        }
        guard committed, !closed, browser.url == page, let info = value as? [String: Any] else { return nil }
        switch info["state"] as? String {
        case "ready":
            if automatic, let canonical = info["canonical"] as? String, !canonical.isEmpty,
               !post.matchesInstagramPost(URL(string: canonical)) { return nil }
            guard let raw = info["url"] as? String, let url = URL(string: raw), MetaFile.accepts(url),
                  let duration = info["duration"] as? Double, duration.isFinite, duration > 0, duration < 115200,
                  let width = info["width"] as? Int, let height = info["height"] as? Int else {
                status = "This video is outside the supported file or duration limits."
                return nil
            }
            status = "Download this video?"
            return Video(url: url, duration: duration, width: width, height: height)
        case "stream": status = "This player doesn’t expose a complete video file. Check the post’s own download options."
        case "restricted": status = "This video has download restrictions."
        case "ambiguous": status = "Play just the video you want to save."
        default:
            if samePost, !busy, !continued, Date() < checkUntil, NativeSession.currentUID == post.uid {
                let clicked = try? await browser.evaluateJavaScript(MetaPlayback.continueOnWeb, in: nil, contentWorld: .defaultClient)
                if clicked as? Bool == true {
                    continued = true
                    status = "Checking the Reel…"
                    return nil
                }
            }
            if samePost, continued, !triedPlayback, !busy, Date() < checkUntil,
               browser.url == page, NativeSession.currentUID == post.uid {
                let started = try? await browser.evaluateJavaScript(MetaPlayback.playInline, in: nil, contentWorld: .defaultClient)
                triedPlayback = started as? Bool == true
            }
            status = "Sign in on the website if asked, then play the video."
        }
        return nil
    }

    func poll() async {
        guard !closed else { return }
        if let current {
            let received = current.progress.completedUnitCount
            if received > MetaFile.maximumBytes { cancel("This video exceeds the 2 GB limit.") }
            else if received > 0 { status = "Downloading · " + ByteCountFormatter.string(fromByteCount: received, countStyle: .file) }
            return
        }
        guard !busy, !probing, export == nil, saveResult == nil else { return }
        probing = true
        defer { probing = false }
        let found = await inspect()
        if !busy && !closed { video = found }
    }

    func downloadVideo() async {
        guard !closed, !busy, saveResult == nil, let selected = video, NativeSession.currentUID == post.uid else { return }
        busy = true
        error = nil
        generation += 1
        let attempt = generation
        // A swipe or a redirect can change the player between detection and tap.
        let confirmed = await inspect()
        guard !closed, attempt == generation else { return }
        guard confirmed?.url == selected.url, NativeSession.currentUID == post.uid else {
            video = nil
            busy = false
            error = "The video changed. Play the one you want and try again."
            return
        }
        expectedDuration = selected.duration
        status = "Starting download…"
        let request = URLRequest(url: selected.url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 60)
        browser.startDownload(using: request) { [weak self] download in
            guard let self, !self.closed, attempt == self.generation else { download.cancel { _ in }; return }
            self.current = download
            download.delegate = self
        }
    }

    func download(_ download: WKDownload, willPerformHTTPRedirection response: HTTPURLResponse,
                  newRequest request: URLRequest, decisionHandler: @escaping (WKDownload.RedirectPolicy) -> Void) {
        guard download === current, MetaFile.accepts(request.url) else {
            decisionHandler(.cancel)
            if download === current { cancel("The site redirected away from the video file.") }
            return
        }
        decisionHandler(.allow)
    }

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        guard download === current, MetaFile.acceptsResponse(response), let url = response.url else {
            completionHandler(nil)
            if download === current { cancel("This link expired or did not return a complete video under 2 GB. Replay the post.") }
            return
        }
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true,
                                                    attributes: [.protectionKey: FileProtectionType.complete])
            let file = folder.appendingPathComponent(post.provider + "-video." + url.pathExtension.lowercased())
            destination = file
            expectedSize = response.expectedContentLength
            completionHandler(file)
        } catch {
            completionHandler(nil)
            cancel("Could not prepare a temporary file. Check available iPhone storage.")
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard download === current, let file = destination else { return }
        current = nil
        status = "Checking video…"
        let attempt = generation
        Task { [weak self] in
            guard let self, !self.closed, attempt == self.generation else { return }
            let asset = AVURLAsset(url: file)
            let duration = try? await asset.load(.duration)
            let tracks = try? await asset.loadTracks(withMediaType: .video)
            guard !self.closed, attempt == self.generation else { return }
            guard self.post.uid == NativeSession.currentUID,
                  let size = try? file.resourceValues(forKeys: [.fileSizeKey]).fileSize,
                  size > 0, Int64(size) <= MetaFile.maximumBytes,
                  self.expectedSize < 0 || self.expectedSize == Int64(size),
                  let duration, duration.seconds.isFinite, duration.seconds > 0,
                  abs(duration.seconds - self.expectedDuration) < 1.5, tracks?.isEmpty == false else {
                self.cancel("The file was incomplete or did not match the video. Try playing it again.")
                return
            }
            self.video = nil
            await self.saveVerifiedVideo(file)
        }
    }

    func download(_ download: WKDownload, didFailWithError failure: Error, resumeData: Data?) {
        if download === current { cancel("Download failed. Replay the video to refresh its link.") }
    }

    private func saveVerifiedVideo(_ file: URL) async {
        let attempt = generation
        busy = true
        savingToPhotos = true
        error = nil
        status = "Saving to Photos…"
        // PhotoKit can still be copying when the viewer is torn down.
        // This task owns the file until import finishes or a retry is offered.
        destination = nil
        defer {
            savingToPhotos = false
            if destination != file { try? FileManager.default.removeItem(at: file.deletingLastPathComponent()) }
        }
        let result = await VideoPhotos.saveLocal(file, requestAccess: {
            await DownloadManager.shared.requestPhotoAccess()
        }, onSaved: onPhotoSaved) {
            !self.closed && self.generation == attempt && NativeSession.currentUID == self.post.uid
        }
        guard !closed, generation == attempt else { return }
        guard let result, NativeSession.currentUID == post.uid else { cancel(); return }
        if result != .saved { destination = file }
        status = result.message
        saveResult = result
        busy = false
    }

    func retryPhotos() async {
        guard !closed, !busy, export == nil, saveResult != nil, let file = destination else { return }
        await saveVerifiedVideo(file)
    }

    func offerFiles() {
        guard !closed, !busy, export == nil, saveResult != nil, let file = destination,
              NativeSession.currentUID == post.uid else { return }
        export = Export(url: file)
    }

    private func clearFile() {
        if let destination { try? FileManager.default.removeItem(at: destination.deletingLastPathComponent()) }
        destination = nil
    }

    func cancel(_ message: String? = nil) {
        generation += 1
        let previous = current
        current = nil
        previous?.cancel { _ in }
        clearFile()
        export = nil
        saveResult = nil
        busy = false
        video = nil
        error = message
        status = "Play a video to check again."
    }

    func close() {
        closed = true
        browser.stopLoading()
        browser.navigationDelegate = nil
        cancel()
    }
}

struct PostBrowser: UIViewRepresentable {
    let model: MetaViewerModel
    func makeCoordinator() -> MetaViewerModel { model }
    func makeUIView(context: Context) -> WKWebView {
        model.openPost()
        return model.browser
    }
    func updateUIView(_ uiView: WKWebView, context: Context) {}
    // Full-screen video and the Files sheet can temporarily hide the viewer.
    // Dispose the session only when SwiftUI removes the browser itself.
    static func dismantleUIView(_ uiView: WKWebView, coordinator: MetaViewerModel) {
        coordinator.close()
    }
}

struct MetaViewer: View {
    @StateObject private var model: MetaViewerModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var phase

    init(post: MetaPost) { _model = StateObject(wrappedValue: MetaViewerModel(post: post)) }

    var body: some View {
        NavigationStack {
            VStack(spacing: 0) {
                PostBrowser(model: model)
                Divider()
                VideoSaveControls(model: model, done: { dismiss() })
            }
            .navigationTitle(model.host)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Close") { dismiss() }.disabled(model.savingToPhotos) }
                ToolbarItem(placement: .primaryAction) {
                    Button { model.openPost() } label: { Image(systemName: "arrow.clockwise") }
                        .accessibilityLabel("Reopen original post").disabled(model.busy || model.saveResult != nil)
                }
            }
        }
        .interactiveDismissDisabled(model.busy)
        .task(id: phase) {
            guard phase == .active else { return }
            while !Task.isCancelled {
                guard NativeSession.currentUID == model.post.uid else { dismiss(); return }
                await model.poll()
                do { try await Task.sleep(nanoseconds: 900_000_000) } catch { return }
            }
        }
    }
}

struct VideoSaveControls: View {
    @ObservedObject var model: MetaViewerModel
    let done: () -> Void
    var cancel: (() -> Void)? = nil

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                if model.busy { ProgressView() }
                else if model.saveResult == .saved { Image(systemName: "checkmark.circle.fill").foregroundStyle(.green) }
                VStack(alignment: .leading, spacing: 3) {
                    Text(model.busy ? model.status : model.saveResult?.message ?? model.status)
                        .font(.subheadline.weight(.medium))
                    if let video = model.video, !model.busy {
                        Text("\(video.width) × \(video.height) · \(Int(video.duration.rounded())) s · Save only with permission")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    if let message = model.error { Text(message).font(.caption).foregroundStyle(.orange) }
                }
                Spacer(minLength: 0)
                if model.busy {
                    if !model.savingToPhotos {
                        Button("Cancel", action: cancel ?? { model.cancel() })
                    }
                } else if model.saveResult == .saved {
                    Button("Done", action: done)
                } else if model.saveResult != nil, let cancel {
                    Button("Close", action: cancel)
                } else if model.video != nil {
                    VStack(spacing: 6) {
                        Button("Save to Photos") { Task { await model.downloadVideo() } }.buttonStyle(.borderedProminent)
                        if let cancel { Button("Cancel", action: cancel) }
                    }
                }
            }.padding()
            if let result = model.saveResult, result != .saved, !model.busy {
                HStack {
                    if result == .needsAccess, let settings = URL(string: UIApplication.openSettingsURLString) {
                        Link("Settings", destination: settings)
                    }
                    if result != .restricted {
                        Button("Retry Photos") { Task { await model.retryPhotos() } }.buttonStyle(.borderedProminent)
                    }
                    Button("Save to Files") { model.offerFiles() }.buttonStyle(.bordered)
                }.padding(.horizontal).padding(.bottom)
            }
        }
        .background(.regularMaterial)
        .sheet(item: $model.export) { item in
            FilesExporter(url: item.url) { saved in
                model.export = nil
                if saved { done() }
            }
        }
    }
}
