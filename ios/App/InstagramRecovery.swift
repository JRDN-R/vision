import SwiftUI

/// The workspace gets a result, never a signed media URL. Only an explicit
/// video download already in the local queue may proceed without another tap.
@MainActor
struct InstagramRecovery {
    let model: MetaViewerModel
    let record: DownloadRecord?
    let reply: ((String) -> Void)?

    init(post: MetaPost, record: DownloadRecord?, reply: ((String) -> Void)?) {
        model = MetaViewerModel(post: post, automatic: true)
        self.record = record
        self.reply = reply
        if let record {
            model.recoveryIsCurrent = {
                guard let current = try? DownloadStore.shared.record(id: record.id) else { return false }
                return current.canFinishRecovery(for: record, uid: NativeSession.currentUID)
            }
            model.onPhotoSaved = { asset in
                _ = try? DownloadStore.shared.update(id: record.id) { item in
                    item.finishRecovery(for: record, uid: NativeSession.currentUID, asset: asset)
                }
                Task { await DownloadManager.shared.refresh() }
            }
        }
    }

    static func candidate(_ item: DownloadRecord, uid: String?) -> MetaPost? {
        guard item.uid == uid, item.mode == .video, item.status == .failed,
              item.jobID != nil, item.localFilename == nil, item.savedAssetIdentifier == nil,
              // This specific PC diagnostic refers to the relay, not the video.
              let reason = item.lastError?.lowercased().replacingOccurrences(
                  of: "the protected network relay failed its startup check.", with: ""),
              !["drm", "protected", "rate limit", "limiting requests", "vision account", "firebase", "verification", "captcha", "too many requests", "session could not be verified"].contains(where: reason.contains),
              ["sign in", "sign-in", "signed-in", "signed in", "login", "log in", "log-in",
               "authentication required", "did not return public media", "could not retrieve this media",
               "could not start its instagram browser", "did not offer one complete video",
               "no public media", "denied this server access", "no downloadable public media",
               "did not return a downloadable stream", "did not return a playable video",
               "no downloadable media was found", "did not return this media", "no public gallery media"].contains(where: reason.contains),
              let post = MetaPost(item.sourceURL, uid: item.uid), post.matchesInstagramPost(post.url) else { return nil }
        return post
    }
}

/// The WKWebView is attached behind the workspace so WebKit has a viewport.
/// Interaction stays with Vortex. A real login must use the visible viewer.
struct InstagramRecoveryBar: View {
    @ObservedObject var model: MetaViewerModel
    let record: DownloadRecord?
    let finish: (String) -> Void
    @Environment(\.scenePhase) private var phase
    @State private var started = false
    @State private var offerDeadline: Date?

    var body: some View {
        Group {
            if model.busy || model.saveResult != nil || (model.video != nil && record == nil) {
                VideoSaveControls(model: model, done: { finish(model.saveResult == .saved ? "saved" : "exported") },
                                  cancel: { finish("cancelled") })
            } else {
                HStack(spacing: 12) {
                    ProgressView()
                    Text("Checking Instagram on this iPhone…").font(.subheadline)
                    Spacer()
                    Button("Cancel") { finish("cancelled") }
                }.padding().background(.regularMaterial)
            }
        }
        .task(id: phase) {
            guard phase == .active else { return }
            while !Task.isCancelled {
                guard NativeSession.currentUID == model.post.uid else { finish("cancelled"); return }
                if model.saveResult == .saved {
                    do { try await Task.sleep(for: .seconds(2)) } catch { return }
                    finish("saved")
                    return
                }
                if !model.busy && model.saveResult == nil {
                    if let record {
                        guard let current = try? DownloadStore.shared.record(id: record.id),
                              current.jobID == record.jobID, current.retryAttempt == record.retryAttempt,
                              current.status == .failed else { finish("cancelled"); return }
                    }
                    let timedOut = offerDeadline.map { Date() >= $0 } ?? model.checkExpired
                    if model.error != nil || timedOut { finish("unavailable"); return }
                }
                await model.poll()
                guard !Task.isCancelled, NativeSession.currentUID == model.post.uid else { return }
                if !started, model.video != nil, !model.busy, model.saveResult == nil {
                    started = true
                    if record != nil { await model.downloadVideo() }
                    else { offerDeadline = Date().addingTimeInterval(60) }
                }
                do { try await Task.sleep(for: .milliseconds(400)) } catch { return }
            }
        }
    }
}
