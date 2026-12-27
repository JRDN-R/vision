import Foundation
import Photos

/// The app, background transfer and share extension all add just the verified
/// file. PhotoKit copies it before returning. No library read access is needed.
enum VideoPhotos {
    enum Result: Equatable {
        case saved, needsAccess, restricted, failed

        var message: String {
            switch self {
            case .saved: return "Saved to Photos"
            case .needsAccess: return "Allow Vision to add videos to Photos in Settings, then retry."
            case .restricted: return "Photos access is restricted on this device."
            case .failed: return "Photos couldn’t import this video. Check storage and try again."
            }
        }
    }

    static func add(_ file: URL) async throws -> String {
        var assetID: String?
        try await PHPhotoLibrary.shared().performChanges {
            assetID = PHAssetChangeRequest.creationRequestForAssetFromVideo(atFileURL: file)?.placeholderForCreatedAsset?.localIdentifier
        }
        guard let assetID else { throw VortexClientError.invalidArchive("Photos could not import this video. Try Save to Files.") }
        return assetID
    }

    /// Only the foreground app supplies a permission request. Recheck ownership
    /// after a system prompt before writing a private video to the library.
    @MainActor
    static func saveLocal(_ file: URL, requestAccess: (() async -> Void)? = nil,
                          authorization: () -> PHAuthorizationStatus = { PHPhotoLibrary.authorizationStatus(for: .addOnly) },
                          write: (URL) async throws -> String = add,
                          onSaved: ((String) -> Void)? = nil,
                          isCurrent: () -> Bool) async -> Result? {
        guard !Task.isCancelled, isCurrent() else { return nil }
        guard file.isFileURL, ["mp4", "mov", "m4v"].contains(file.pathExtension.lowercased()) else { return .failed }
        var access = authorization()
        if access == .notDetermined, let requestAccess {
            await requestAccess()
            guard !Task.isCancelled, isCurrent() else { return nil }
            access = authorization()
        }
        switch access {
        case .authorized, .limited:
            do {
                let assetID = try await write(file)
                guard !Task.isCancelled, isCurrent() else { return nil }
                onSaved?(assetID)
                return .saved
            } catch { return .failed }
        case .restricted: return .restricted
        default: return .needsAccess
        }
    }
}
