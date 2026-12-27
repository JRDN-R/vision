import XCTest
import Photos
@testable import Vision

final class VideoPhotosTests: XCTestCase {
    private let file = URL(fileURLWithPath: "/tmp/verified-video.mp4")

    @MainActor
    func testFirstSaveRequestsAccessOnceAndReportsCreatedAsset() async {
        var access = PHAuthorizationStatus.notDetermined
        var requests = 0
        var writes = [URL]()
        var saved = [String]()
        let result = await VideoPhotos.saveLocal(file, requestAccess: {
            requests += 1
            access = .authorized
        }, authorization: { access }, write: { url in
            writes.append(url)
            return "asset"
        }, onSaved: { saved.append($0) }) { true }
        XCTAssertEqual(result, .saved)
        XCTAssertEqual(requests, 1)
        XCTAssertEqual(writes, [file])
        XCTAssertEqual(saved, ["asset"])
    }

    @MainActor
    func testExtensionUsesExistingAccessWithoutPrompting() async {
        for access in [PHAuthorizationStatus.authorized, .limited, .notDetermined, .restricted, .denied] {
            var writes = 0
            let result = await VideoPhotos.saveLocal(file, authorization: { access }, write: { _ in
                writes += 1
                return "asset"
            }) { true }
            let canSave = access == .authorized || access == .limited
            XCTAssertEqual(writes, canSave ? 1 : 0)
            XCTAssertEqual(result, canSave ? .saved : (access == .restricted ? .restricted : .needsAccess))
        }
    }

    @MainActor
    func testAccountChangeDuringPromptAbortsSave() async {
        var current = true
        let result = await VideoPhotos.saveLocal(file, requestAccess: { current = false },
            authorization: { current ? .notDetermined : .authorized },
            write: { _ in XCTFail("Stale account"); return "asset" }) { current }
        XCTAssertNil(result)
    }

    @MainActor
    func testDeniedOrFailedWritesNeverReportSuccessAndCanRetryWithSameFile() async {
        var access = PHAuthorizationStatus.notDetermined
        let denied = await VideoPhotos.saveLocal(file, requestAccess: { access = .denied },
            authorization: { access }, write: { _ in XCTFail("No permission"); return "asset" }) { true }
        XCTAssertEqual(denied, .needsAccess)
        let failed = await VideoPhotos.saveLocal(file, authorization: { .authorized },
            write: { _ in throw CocoaError(.fileWriteOutOfSpace) },
            onSaved: { _ in XCTFail("Failed import") }) { true }
        XCTAssertEqual(failed, .failed)
        let retry = await VideoPhotos.saveLocal(file, authorization: { .authorized },
            write: { url in XCTAssertEqual(url, self.file); return "asset" }) { true }
        XCTAssertEqual(retry, .saved)
    }

    @MainActor
    func testOnlyLocalVideoFilesAreEligible() async {
        for input in [URL(string: "https://example.org/file.mp4")!, file.deletingPathExtension().appendingPathExtension("m4a")] {
            let result = await VideoPhotos.saveLocal(input, requestAccess: { XCTFail("Unexpected permission request") },
                authorization: { .notDetermined }, write: { _ in XCTFail("Unexpected import"); return "asset" }) { true }
            XCTAssertEqual(result, .failed)
        }
    }
}
