import UIKit
import UniformTypeIdentifiers

/// A video from an active Safari player uses a foreground local transfer.
/// Ordinary public links still use the server and system background queue.
final class ShareViewController: UIViewController, UIDocumentPickerDelegate {
    private let headline = UILabel()
    private let detail = UILabel()
    private let spinner = UIActivityIndicatorView(style: .large)
    private let doneButton = UIButton(type: .system)
    private let retryButton = UIButton(type: .system)
    private let safariButton = UIButton(type: .system)
    private let filesButton = UIButton(type: .system)
    private var safariFile: (url: URL, uid: String)?
    private let localDownload = SafariVideoDownload()
    private var safariPost: SafariPost?
    private var retainedSessions: [URLSession] = []
    private let transferDelegate = ShareTransferDelegate()
    private var submissionTask: Task<Void, Never>?
    private var recordIDs: [String] = []

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = UIColor(red: 0.055, green: 0.065, blue: 0.06, alpha: 1)
        let icon = UIImageView(image: UIImage(systemName: "arrow.down.circle.fill"))
        icon.tintColor = .systemGreen
        icon.contentMode = .scaleAspectFit
        icon.heightAnchor.constraint(equalToConstant: 46).isActive = true
        headline.font = .preferredFont(forTextStyle: .title2)
        headline.textColor = .white
        headline.textAlignment = .center
        headline.numberOfLines = 0
        headline.text = "Checking shared link"
        detail.font = .preferredFont(forTextStyle: .subheadline)
        detail.textColor = .lightGray
        detail.textAlignment = .center
        detail.numberOfLines = 0
        detail.text = "Balanced quality · MP4 video or M4A audio"
        spinner.color = .systemGreen
        spinner.startAnimating()
        doneButton.setTitle("Done", for: .normal)
        doneButton.addTarget(self, action: #selector(finish), for: .touchUpInside)
        doneButton.isHidden = true
        retryButton.setTitle("Try again", for: .normal)
        retryButton.addTarget(self, action: #selector(retry), for: .touchUpInside)
        retryButton.isHidden = true
        safariButton.configuration = .filled()
        safariButton.addTarget(self, action: #selector(continueSafari), for: .touchUpInside)
        safariButton.isHidden = true
        filesButton.setTitle("Save to Files", for: .normal)
        filesButton.addTarget(self, action: #selector(exportSafariFile), for: .touchUpInside)
        filesButton.isHidden = true
        let stack = UIStackView(arrangedSubviews: [icon, headline, detail, spinner, safariButton, filesButton, retryButton, doneButton])
        stack.axis = .vertical
        stack.spacing = 16
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.leadingAnchor, constant: 28),
            stack.trailingAnchor.constraint(equalTo: view.safeAreaLayoutGuide.trailingAnchor, constant: -28),
            stack.topAnchor.constraint(equalTo: view.safeAreaLayoutGuide.topAnchor, constant: 30),
            stack.bottomAnchor.constraint(lessThanOrEqualTo: view.safeAreaLayoutGuide.bottomAnchor, constant: -24)
        ])
        preferredContentSize = CGSize(width: 380, height: 410)
        submissionTask = Task { @MainActor in await start() }
    }

    @MainActor
    private func start() async {
        do {
            guard let uid = NativeSession.currentUID else { throw VortexClientError.signedOut }
            // Safari can include a normal URL attachment alongside the page
            // snapshot. Resolve the snapshot before touching the public queue.
            let snapshot = await safariSnapshot()
            guard !Task.isCancelled else { return }
            if let snapshot, snapshot["state"] as? String != "page" {
                guard let raw = snapshot["page"] as? String, let page = URL(string: raw),
                      let post = SafariPost(page: page, result: snapshot, uid: uid) else {
                    throw VortexClientError.invalidURL
                }
                offerSafari(post)
                return
            }
            var urls = await sharedURLs()
            if urls.isEmpty, let raw = snapshot?["page"] as? String,
               let url = URL(string: raw), let checked = SharedLinks.validated(url) { urls = [checked] }
            guard !Task.isCancelled else { return }
            if urls.contains(where: SafariPost.handles) {
                guard urls.count == 1, let page = urls.first,
                      let post = SafariPost(page: page, result: [:], uid: uid) else {
                    throw VortexAPIError(message: "Share a single Facebook or Instagram post from Safari.", statusCode: 400)
                }
                offerSafari(post)
                return
            }
            try await enqueuePublic(urls, uid: uid)
        } catch { showError(error) }
    }

    private func enqueuePublic(_ urls: [URL], uid: String) async throws {
        guard !urls.isEmpty else { throw VortexClientError.invalidURL }
        guard NativeSession.currentUID == uid else { throw NativeSessionError.accountChanged }
        let defaults = UserDefaults(suiteName: AppConfiguration.appGroupIdentifier)
        let format = defaults?.string(forKey: "vortexVideoFormat") == "mov" ? "mov" : "mp4"
        let records = urls.map { DownloadRecord(uid: uid, url: $0, selection: .automatic, videoFormat: format) }
        try DownloadStore.shared.insert(records)
        recordIDs = records.map(\.id)
        try await submit(uid: uid)
    }

    private func safariSnapshot() async -> [String: Any]? {
        let type = UTType.propertyList.identifier
        for item in (extensionContext?.inputItems as? [NSExtensionItem]) ?? [] {
            for provider in (item.attachments ?? []).prefix(20) where provider.hasItemConformingToTypeIdentifier(type) {
                guard !Task.isCancelled else { return nil }
                guard let value = try? await itemValue(provider, type: type) as? [String: Any],
                      let data = value[NSExtensionJavaScriptPreprocessingResultsKey] as? [String: Any],
                      data["vortexSafari"] as? Int == 1 else { continue }
                return data
            }
        }
        return nil
    }

    private func offerSafari(_ post: SafariPost) {
        guard post.uid == NativeSession.currentUID else { showError(NativeSessionError.accountChanged); return }
        safariPost = post
        spinner.stopAnimating()
        headline.text = post.provider + (post.video == nil ? " post" : " video")
        detail.text = post.message + (post.publicPost == nil ? "" : "\nA public lookup sends the post link to FUPCJ Server.")
        safariButton.setTitle(post.video == nil ? "Try public lookup" : "Save to Photos", for: .normal)
        safariButton.isHidden = post.video == nil && post.publicPost == nil
        doneButton.isHidden = false
    }

    @objc private func continueSafari() {
        if safariFile != nil {
            safariButton.isHidden = true
            submissionTask = Task { @MainActor in await saveSafariVideo() }
            return
        }
        guard let post = safariPost else { return }
        safariPost = nil
        safariButton.isHidden = true
        guard post.uid == NativeSession.currentUID else { showError(NativeSessionError.accountChanged); return }
        if let url = post.publicPost {
            submissionTask = Task { @MainActor in
                do { try await enqueuePublic([url], uid: post.uid) }
                catch { showError(error) }
            }
            return
        }
        guard let video = post.video else { return }
        spinner.startAnimating()
        headline.text = "Saving video"
        detail.text = "Keep this sheet open while Vortex checks the video."
        doneButton.setTitle("Cancel", for: .normal)
        submissionTask = Task { @MainActor in
            do {
                let file = try await localDownload.save(url: video.url, duration: video.duration, provider: post.provider)
                guard !Task.isCancelled, post.uid == NativeSession.currentUID else {
                    localDownload.cancel()
                    if !Task.isCancelled { showError(NativeSessionError.accountChanged) }
                    return
                }
                safariFile = (file, post.uid)
                await saveSafariVideo()
            } catch {
                guard !Task.isCancelled else { return }
                localDownload.cancel()
                spinner.stopAnimating()
                headline.text = "Couldn’t save this video"
                detail.text = "Replay the post in Safari and share it again. If the file needs a login, open the post privately in Vision’s iPhone downloads."
                doneButton.setTitle("Done", for: .normal)
            }
        }
    }

    private func saveSafariVideo() async {
        guard let file = safariFile, !Task.isCancelled else { return }
        spinner.startAnimating()
        headline.text = "Saving to Photos…"
        detail.text = "Keep this sheet open."
        filesButton.isHidden = true
        doneButton.isHidden = true
        let result = await VideoPhotos.saveLocal(file.url) { NativeSession.currentUID == file.uid }
        guard !Task.isCancelled else { return }
        spinner.stopAnimating()
        doneButton.setTitle("Done", for: .normal)
        doneButton.isHidden = false
        guard let result, NativeSession.currentUID == file.uid else {
            localDownload.cancel()
            safariFile = nil
            showError(NativeSessionError.accountChanged)
            return
        }
        if result == .saved {
            localDownload.cancel()
            safariFile = nil
            headline.text = result.message
            detail.text = "You can close this sheet."
            return
        }
        headline.text = "Video downloaded"
        detail.text = result == .needsAccess ? "Enable Photos saving in Vision’s iPhone settings, then retry." : result.message
        safariButton.setTitle("Retry Photos", for: .normal)
        safariButton.isHidden = result == .restricted
        filesButton.isHidden = false
    }

    @objc private func exportSafariFile() {
        guard let file = safariFile, file.uid == NativeSession.currentUID else {
            showError(NativeSessionError.accountChanged)
            return
        }
        let picker = UIDocumentPickerViewController(forExporting: [file.url], asCopy: true)
        picker.delegate = self
        present(picker, animated: true)
    }

    func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL]) { finish() }

    @MainActor
    private func submit(uid: String) async throws {
        headline.text = "Sending to FUPCJ Server"
        spinner.startAnimating()
        doneButton.isHidden = true
        retryButton.isHidden = true
        try await TransferScheduler.submitPending(uid: uid)
        if let session = try await TransferScheduler.scheduleNext(uid: uid, delegate: transferDelegate) { retainedSessions.append(session) }
        let records = try DownloadStore.shared.records(uid: uid).filter { recordIDs.contains($0.id) }
        let accepted = records.filter { $0.jobID != nil }.count
        let pending = records.filter { $0.status == .pending }.count
        let failed = records.filter { $0.status == .failed }
        spinner.stopAnimating()
        doneButton.isHidden = false
        if accepted > 0 {
            headline.text = accepted == 1 ? "Vortex download started" : "\(accepted) Vortex downloads started"
            if pending > 0 {
                detail.text = "FUPCJ Server is processing your links. \(pending) more are saved in Vision waiting for queue space. Open Vision to send those links and see progress."
            } else if !failed.isEmpty {
                detail.text = "\(accepted) accepted. \(failed.count) could not start. Open Vision Downloads to retry them."
            } else {
                detail.text = "FUPCJ Server keeps working after this closes. Videos save to Photos if access is enabled. Open Vision for Dynamic Island progress and to choose where audio saves in Files."
            }
            // The download task was resumed and its shared record committed
            // before completing the extension request.
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.2) { [weak self] in self?.finish() }
        } else if pending > 0 {
            headline.text = "Links saved in Vision"
            detail.text = "The server queue is full. Open Vision to send these links when a slot becomes available."
        } else {
            throw VortexAPIError(message: failed.first?.lastError ?? "The server could not accept this link.", statusCode: 400)
        }
    }

    @MainActor
    private func sharedURLs() async -> [URL] {
        var values: [URL] = []
        for item in (extensionContext?.inputItems as? [NSExtensionItem]) ?? [] {
            if let text = item.attributedContentText?.string { values.append(contentsOf: SharedLinks.extract(from: text)) }
            for provider in (item.attachments ?? []).prefix(20) {
                if Task.isCancelled { return [] }
                if provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) {
                    if let value = try? await itemValue(provider, type: UTType.url.identifier) {
                        if let url = value as? URL, let checked = SharedLinks.validated(url) { values.append(checked) }
                        else if let text = value as? String { values.append(contentsOf: SharedLinks.extract(from: text)) }
                    }
                } else if provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier) {
                    if let value = try? await itemValue(provider, type: UTType.plainText.identifier) {
                        if let text = value as? String { values.append(contentsOf: SharedLinks.extract(from: text)) }
                        else if let text = value as? NSAttributedString { values.append(contentsOf: SharedLinks.extract(from: text.string)) }
                        else if let data = value as? Data, data.count <= 128 * 1024, let text = String(data: data, encoding: .utf8) {
                            values.append(contentsOf: SharedLinks.extract(from: text))
                        }
                    }
                }
                if values.count >= SharedLinks.maximumCount { break }
            }
            if values.count >= SharedLinks.maximumCount { break }
        }
        var seen = Set<String>()
        return Array(values.filter { seen.insert($0.absoluteString).inserted }.prefix(SharedLinks.maximumCount))
    }

    private func itemValue(_ provider: NSItemProvider, type: String) async throws -> NSSecureCoding? {
        try await withCheckedThrowingContinuation { continuation in
            provider.loadItem(forTypeIdentifier: type, options: nil) { value, error in
                if let error { continuation.resume(throwing: error) }
                else { continuation.resume(returning: value) }
            }
        }
    }

    @MainActor
    private func showError(_ error: Error) {
        spinner.stopAnimating()
        headline.text = "Vortex needs your attention"
        detail.text = error.localizedDescription
        doneButton.isHidden = false
        retryButton.isHidden = recordIDs.isEmpty || NativeSession.currentUID == nil
    }

    @objc private func retry() {
        submissionTask = Task { @MainActor in
            guard let uid = NativeSession.currentUID else { showError(VortexClientError.signedOut); return }
            do {
                for id in recordIDs {
                    try DownloadStore.shared.update(id: id) { current in
                        if current.status == .failed {
                            current.status = current.jobID == nil ? .pending : .queued
                            current.sessionIdentifier = nil
                            current.lastError = nil
                            current.failureNotificationAt = nil
                            current.liveActivityJobID = nil
                        }
                    }
                }
                try await submit(uid: uid)
            } catch { showError(error) }
        }
    }

    @objc private func finish() {
        submissionTask?.cancel()
        localDownload.cancel()
        safariPost = nil
        safariFile = nil
        extensionContext?.completeRequest(returningItems: nil, completionHandler: nil)
    }
}

/// If a tiny file finishes before the share UI closes, this delegate receives
/// it here. Once the extension exits, iOS delivers the session to Vision instead.
private final class ShareTransferDelegate: NSObject, URLSessionDownloadDelegate {
    private var followingSessions: [URLSession] = []

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        guard let identifier = session.configuration.identifier,
              let record = try? DownloadStore.shared.record(sessionIdentifier: identifier),
              record.uid == NativeSession.currentUID, record.status != .cancelled else { return }
        let status = (downloadTask.response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            let error = TransferFailure.httpError(status, at: location)
            Task {
                if let failed = await TransferFailure.reconcile(error, sessionIdentifier: identifier) {
                    await CompletionNotification.sendFailure(failed)
                }
            }
            return
        }
        do {
            let archive = try TransferCompletion.preserve(location, record: record)
            Task {
                do {
                    if let final = try await TransferCompletion.finish(recordID: record.id, archive: archive) { await CompletionNotification.send(final) }
                    if NativeSession.currentUID == record.uid,
                       let next = try await TransferScheduler.scheduleNext(uid: record.uid, delegate: self) {
                        await MainActor.run { self.followingSessions.append(next) }
                    }
                } catch {
                    // The shared finalizer keeps either a validated local file
                    // or a durable, explicit retry state for the main app.
                    if let failed = try? DownloadStore.shared.record(id: record.id) {
                        await CompletionNotification.sendFailure(failed)
                    }
                }
            }
        } catch {
            let failed = try? DownloadStore.shared.update(id: record.id) { current in
                current.status = .failed
                current.phase = "Open Vision to retry the transfer"
                current.lastError = error.localizedDescription
                current.sessionIdentifier = nil
            }
            if let failed { Task { await CompletionNotification.sendFailure(failed) } }
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let error, let identifier = session.configuration.identifier else { return }
        Task {
            if let failed = await TransferFailure.reconcile(error, sessionIdentifier: identifier) {
                await CompletionNotification.sendFailure(failed)
            }
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
}
