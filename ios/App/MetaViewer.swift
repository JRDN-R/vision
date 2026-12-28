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
    var recoveryIsCurrent: (() -> Bool)?
    private var current: WKDownload?
    private var destination: URL?
    private var generation = 0
    private var closed = false
    private var committed = false
    private var probing = false
    private var expectedSize: Int64 = -1
    private var expectedDuration: Double = 0
    private let automatic: Bool
    private let currentUID: () -> String?
    private var target: MetaPost
    private var activeNavigation: WKNavigation?
    private var committedPage: URL?
    private var continued = false
    private var triedPlayback = false
    private var checkUntil = Date.distantPast
    private var firstLoadLimit = Date.distantFuture
    private var probeFailures = 0

    var checkExpired: Bool {
        Date() >= (checkUntil == .distantPast ? firstLoadLimit : checkUntil)
    }

    init(post: MetaPost, automatic: Bool = false, currentUID: @escaping () -> String? = { NativeSession.currentUID }) {
        self.post = post
        self.target = post
        self.currentUID = currentUID
        self.automatic = automatic
        host = post.url.host ?? post.provider
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .nonPersistent()
        config.allowsInlineMediaPlayback = true
        config.mediaTypesRequiringUserActionForPlayback = post.provider == "Instagram" ? .audio : .all
        if post.provider == "Instagram" { config.defaultWebpagePreferences.preferredContentMode = .mobile }
        browser = WKWebView(frame: .zero, configuration: config)
        super.init()
        if post.provider == "Instagram" {
            // Instagram can give embedded WebKit a segmented blob player even
            // for a Reel it offers to mobile Safari as a complete MP4.
            // Request that mobile layout only in this disposable viewer.
            let os = ProcessInfo.processInfo.operatingSystemVersion
            let version = "\(os.majorVersion).\(os.minorVersion)"
            let cpu = version.replacingOccurrences(of: ".", with: "_")
            browser.customUserAgent = "Mozilla/5.0 (iPhone; CPU iPhone OS \(cpu) like Mac OS X) " +
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/\(version) Mobile/15E148 Safari/604.1"
        }
        browser.navigationDelegate = self
        browser.allowsBackForwardNavigationGestures = !automatic
    }

    func openPost() {
        guard !busy, !closed else { return }
        target = post
        committed = false
        committedPage = nil
        continued = false
        triedPlayback = false
        probeFailures = 0
        checkUntil = .distantPast
        firstLoadLimit = Date().addingTimeInterval(18)
        error = nil
        activeNavigation = browser.load(URLRequest(url: post.url))
    }

    // For a share link, only Instagram's initial top-level navigation can
    // supply the actual shortcode. Once bound it cannot switch to a new Reel.
    private func mayResolveShare(_ url: URL?) -> Bool {
        committedPage == nil && target.resolvedInstagramShare(url) != nil
    }

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if action.targetFrame?.isMainFrame == false { decisionHandler(.allow); return }
        let url = action.request.url
        let resolving = action.navigationType == .other && action.targetFrame?.isMainFrame == true && mayResolveShare(url)
        guard !closed, MetaPost.browserHost(url) != nil,
              !automatic || target.matchesInstagramPost(url) || resolving else {
            decisionHandler(.cancel)
            // An attempted handoff to the Instagram app must not invalidate
            // the still-visible website or stop looking for its web option.
            if automatic && !target.matchesInstagramPost(committedPage) && url?.scheme == "https" {
                error = "Instagram needs you to open the post yourself."
            } else if !automatic && action.navigationType == .linkActivated {
                error = "This viewer only opens Facebook and Instagram. Return to the post to continue."
            }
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
        guard response.isForMainFrame else { decisionHandler(.allow); return }
        let url = response.response.url
        if committedPage == nil, let resolved = target.resolvedInstagramShare(url) { target = resolved }
        let allowed = MetaPost.browserHost(url) != nil && (!automatic || target.matchesInstagramPost(url))
        if !allowed && automatic { error = "Instagram needs you to open the post yourself." }
        decisionHandler(allowed ? .allow : .cancel)
    }

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
        activeNavigation = navigation
        committed = false
        video = nil
        error = nil
        if !busy { status = continued ? "Opening the Reel in the browser…" : "Opening the post…" }
    }

    private func documentReady(_ webView: WKWebView) {
        guard !closed, let page = webView.url, let value = MetaPost.browserHost(page),
              !automatic || target.matchesInstagramPost(page) else { return }
        host = value
        committed = true
        committedPage = page
        // The web choice can load a second document at the original path
        // with a different query. Do not spend the entire budget connecting.
        if checkUntil == .distantPast {
            checkUntil = Date().addingTimeInterval(16)
        }
        if !busy && video == nil {
            status = target.matchesInstagramPost(page) ? "Checking the Reel…" : "Sign in if asked, then play the video."
        }
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
        guard navigation === activeNavigation else { return }
        documentReady(webView)
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard navigation === activeNavigation else { return }
        documentReady(webView)
        Task { [weak self] in await self?.poll() }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError failure: Error) {
        guard navigation === activeNavigation else { return }
        if (failure as NSError).code == NSURLErrorCancelled, let previous = committedPage,
           webView.url == previous || (target.matchesInstagramPost(previous) && target.matchesInstagramPost(webView.url)) {
            documentReady(webView)
        } else { pageFailed() }
    }
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError failure: Error) {
        guard navigation === activeNavigation else { return }
        if (failure as NSError).code != NSURLErrorCancelled { pageFailed() }
    }
    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { pageFailed() }

    private func pageFailed() {
        committed = false
        video = nil
        error = "The post could not load. Reopen it or use the original app."
    }

    private func inspect() async -> Video? {
        guard committed, !closed, let page = browser.url, MetaPost.browserHost(page) != nil,
              currentUID() == post.uid else { return nil }
        let samePost = target.matchesInstagramPost(page)
        guard !automatic || samePost else { return nil }
        let navigation = activeNavigation
        let mayAct = samePost && !checkExpired && !busy
        // The local check is mounted behind the workspace. Use the foreground
        // scene for visibility here, just as Safari uses the active share sheet.
        let foreground = browser.window?.windowScene?.activationState == .foregroundActive
        guard !automatic || foreground else { return nil }
        let script = """
            if (location.href !== page) return {state:'changing'};
            if (automatic && Array.from(document.querySelectorAll('input[type=password],input[autocomplete="one-time-code"]')).some(el =>
                el.getClientRects().length && getComputedStyle(el).visibility === 'visible' &&
                (!el.checkVisibility || el.checkVisibility({opacityProperty:true,visibilityProperty:true}))))
                return {state:'login'};
            const result = \(MetaPlayback.inspect);
            if (checkPrompt && result.state !== 'restricted' && result.state !== 'ambiguous' &&
                \(MetaPlayback.continueOnWeb)) return {state:'continued'};
            if (startPlayback && result.state === 'idle' && \(MetaPlayback.playInline)) return {state:'starting'};
            if (result.state === 'ready' && automatic)
                result.canonical = document.querySelector('meta[property="og:url"]')?.content || '';
            return result;
            """
        let value: Any?
        do {
            value = try await browser.callAsyncJavaScript(
                automatic ? script.replacingOccurrences(of: "document.hidden || ", with: "") : script,
                arguments: ["page": page.absoluteString, "automatic": automatic,
                            "checkPrompt": mayAct && !continued, "startPlayback": mayAct && !triedPlayback],
                in: nil, contentWorld: .defaultClient)
        } catch {
            // A same-post navigation can tear down the old JS context during
            // the click. Let didCommit/didFinish resume on the new document.
            guard navigation === activeNavigation, committed, !closed else { return nil }
            probeFailures += 1
            if probeFailures >= 3 {
                status = "Couldn’t check this page. Reopen the post or play the video."
            }
            return nil
        }
        guard committed, !closed, navigation === activeNavigation, browser.url == page,
              currentUID() == post.uid, let info = value as? [String: Any] else { return nil }
        probeFailures = 0
        switch info["state"] as? String {
        case "continued":
            continued = true
            triedPlayback = false
            status = "Opening the Reel in the browser…"
        case "starting":
            triedPlayback = true
            status = "Checking playback…"
        case "login":
            self.error = "Instagram needs you to sign in."
        case "changing":
            break
        case "ready":
            if automatic, let canonical = info["canonical"] as? String, !canonical.isEmpty,
               !target.matchesInstagramPost(URL(string: canonical)) { return nil }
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
            status = samePost && !checkExpired ? "Checking the Reel…" : "Sign in if asked, then play the video."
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
                && (self.recoveryIsCurrent?() ?? true)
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
                do { try await Task.sleep(for: .milliseconds(model.checkExpired ? 900 : 350)) } catch { return }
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
