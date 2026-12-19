import Foundation
import AVFoundation

/// A short-lived transfer owned by the open share sheet. Never put a signed
/// playback URL in the shared download store or the public worker queue.
@MainActor
final class SafariVideoDownload {
    private var session: URLSession?
    private var folder: URL?

    func save(url: URL, duration: Double, provider: String) async throws -> URL {
        try Task.checkCancellation()
        guard MetaFile.accepts(url), duration.isFinite, duration > 0, duration < 115200,
              provider == "Facebook" || provider == "Instagram" else { throw URLError(.badURL) }
        cancel()
        let config = URLSessionConfiguration.ephemeral
        config.httpShouldSetCookies = false
        config.httpCookieStorage = nil
        config.urlCredentialStorage = nil
        config.urlCache = nil
        let current = URLSession(configuration: config)
        session = current
        defer {
            current.invalidateAndCancel()
            if session === current { session = nil }
        }
        let request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 60)
        let (temporary, response) = try await current.download(for: request, delegate: SafariVideoPolicy())
        let files = FileManager.default
        defer { try? files.removeItem(at: temporary) }
        guard session === current, !Task.isCancelled else { throw CancellationError() }
        guard MetaFile.acceptsResponse(response), let finalURL = response.url,
              let size = try temporary.resourceValues(forKeys: [.fileSizeKey]).fileSize,
              size > 0, Int64(size) <= MetaFile.maximumBytes,
              response.expectedContentLength < 0 || response.expectedContentLength == Int64(size)
        else { throw URLError(.badServerResponse) }

        let directory = files.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        let file = directory.appendingPathComponent(provider + "-video." + finalURL.pathExtension.lowercased())
        let protection: [FileAttributeKey: Any] = [.protectionKey: FileProtectionType.complete]
        try files.createDirectory(at: directory, withIntermediateDirectories: false, attributes: protection)
        folder = directory
        var ready = false
        defer { if !ready && folder == directory { clearFile() } }
        try files.setAttributes(protection, ofItemAtPath: temporary.path)
        try files.moveItem(at: temporary, to: file)

        let asset = AVURLAsset(url: file)
        let actual = try await asset.load(.duration)
        let tracks = try await asset.loadTracks(withMediaType: .video)
        guard session === current, !Task.isCancelled else { throw CancellationError() }
        guard actual.seconds.isFinite, actual.seconds > 0, abs(actual.seconds - duration) < 1.5,
              !tracks.isEmpty else { throw URLError(.cannotDecodeContentData) }
        ready = true
        return file
    }

    func cancel() {
        session?.invalidateAndCancel()
        session = nil
        clearFile()
    }

    private func clearFile() {
        if let folder { try? FileManager.default.removeItem(at: folder) }
        folder = nil
    }

    deinit {
        session?.invalidateAndCancel()
        if let folder { try? FileManager.default.removeItem(at: folder) }
    }
}

private final class SafariVideoPolicy: NSObject, URLSessionDownloadDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(MetaFile.accepts(request.url) ? request : nil)
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didWriteData bytesWritten: Int64,
                    totalBytesWritten: Int64, totalBytesExpectedToWrite: Int64) {
        if totalBytesWritten > MetaFile.maximumBytes || totalBytesExpectedToWrite > MetaFile.maximumBytes {
            downloadTask.cancel()
        }
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask, didFinishDownloadingTo location: URL) {
        // The async download(for:delegate:) call owns the temporary result.
    }
}
