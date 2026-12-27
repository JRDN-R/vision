import XCTest
import WebKit
@testable import Vision

final class MetaViewerTests: XCTestCase {
    @MainActor
    func testInstagramCheckStaysOnSamePostAndRequiresActiveDownloadIntent() throws {
        let url = try XCTUnwrap(URL(string: "https://www.instagram.com/reel/Ab_12/?igsh=secret"))
        var record = DownloadRecord(uid: "alice", url: url, selection: .video, videoFormat: "mp4")
        record.jobID = "test"
        record.status = .failed
        record.lastError = "The media website requires sign-in for this request."
        let post = try XCTUnwrap(InstagramRecovery.candidate(record, uid: "alice"))
        XCTAssertTrue(post.matchesInstagramPost(URL(string: "https://m.instagram.com/owner/reels/Ab_12/")))
        for address in ["https://instagram.com/reel/ab_12/", "https://instagram.com/p/different/",
                        "https://instagram.com/accounts/login/", "https://www.facebook.com/reel/Ab_12/",
                        "https://instagram.com.invalid/reel/Ab_12/"] {
            XCTAssertFalse(post.matchesInstagramPost(URL(string: address)))
        }
        XCTAssertNil(InstagramRecovery.candidate(record, uid: "bob"))
        XCTAssertNil(MetaPost("https://instagram.com/p/Ab_12/?img_index=3", uid: "alice"))
        record.mode = .audio
        XCTAssertNil(InstagramRecovery.candidate(record, uid: "alice"))
        record.mode = .video
        record.status = .cancelled
        XCTAssertNil(InstagramRecovery.candidate(record, uid: "alice"))
        record.status = .failed
        for failure in ["The source requires verification.", "DRM-protected, sign in.", "Rate limit", "Disk full.", "Sign in to your Vision account."] {
            record.lastError = failure
            XCTAssertNil(InstagramRecovery.candidate(record, uid: "alice"))
        }
    }

    func testSafariVideoAndPublicLookupAreMutuallyExclusive() throws {
        let page = try XCTUnwrap(URL(string: "https://m.facebook.com/watch/?v=46&fbclid=extra"))
        let file = "https://video.xx.fbcdn.net/v/abcd.mp4?oh=ab%2F12"
        var info: [String: Any] = ["vortexSafari": 1, "page": page.absoluteString,
            "state": "ready", "url": file, "width": 720, "height": 1280, "duration": 26.5]
        let item = try XCTUnwrap(SafariPost(page: page, result: info, uid: "alice"))
        XCTAssertEqual(item.video?.url.absoluteString, file)
        XCTAssertNil(item.publicPost)
        for state in ["ambiguous", "restricted"] {
            info["state"] = state
            let invalid = try XCTUnwrap(SafariPost(page: page, result: info, uid: "alice"))
            XCTAssertNil(invalid.video)
            XCTAssertNil(invalid.publicPost)
        }
        for result in [[:], ["state": "idle"], ["state": "stream"]] {
            let fallback = try XCTUnwrap(SafariPost(page: page, result: result, uid: "alice"))
            XCTAssertNil(fallback.video)
            XCTAssertEqual(fallback.publicPost?.absoluteString, "https://m.facebook.com/watch/?v=46")
        }
    }

    func testSafariNeverQueuesPrivateLinksOrTrustsMalformedSnapshots() throws {
        let page = try XCTUnwrap(URL(string: "https://www.instagram.com/reel/abc/"))
        let file = try XCTUnwrap(URL(string: "https://scontent.cdninstagram.com/v/abc.mp4?sig=secret"))
        let valid: [String: Any] = ["vortexSafari": 1, "page": page.absoluteString,
            "state": "ready", "url": file.absoluteString, "width": 720, "height": 1280, "duration": 26.5]
        XCTAssertTrue(SafariPost.handles(page))
        XCTAssertTrue(SafariPost.handles(file))
        XCTAssertFalse(SafariPost.handles(URL(string: "https://notinstagram.com/reel/abc/")!))
        XCTAssertNil(SafariPost(page: file, result: valid, uid: "alice"))
        XCTAssertNil(SafariPost(page: page, result: valid, uid: ""))
        XCTAssertEqual(SafariPost(page: page, result: valid, uid: "alice")?.provider, "Instagram")
        let bad: [String: Any] = ["vortexSafari": 2, "page": "https://example.org", "width": 0,
            "duration": Double.infinity, "url": "https://scontent.cdninstagram.com/v/abc.mp4?bytestart=0"]
        for (key, value) in bad {
            var fake = valid
            fake[key] = value
            let invalid = try XCTUnwrap(SafariPost(page: page, result: fake, uid: "alice"))
            XCTAssertNil(invalid.video)
            XCTAssertNil(invalid.publicPost)
        }
    }

    func testOnlyPostLinksLaunchTheViewer() throws {
        for value in ["https://www.facebook.com/share/v/abc123/", "https://www.facebook.com/share/r/abc123/",
                      "https://m.facebook.com/user/videos/123/", "https://fb.watch/abc-123/",
                      "https://www.instagram.com/reel/ABC_1/", "https://instagram.com/name/reels/ABC/",
                      "https://facebook.com/groups/123/posts/987/", "https://facebook.com/story.php?story_fbid=10&id=3"] {
            let post = try XCTUnwrap(MetaPost(value, uid: "alice"))
            XCTAssertEqual(post.url.absoluteString, value)
            XCTAssertFalse(AppConfiguration.isTrustedPage(post.url))
        }
        XCTAssertEqual(MetaPost("https://facebook.com/watch/?fbclid=123&v=42#abc", uid: "alice")?.url.absoluteString,
                       "https://facebook.com/watch/?v=42")
        XCTAssertNil(MetaPost("https://facebook.com/reel/3/", uid: ""))
        for raw in ["https://facebook.com/login?next=test", "https://facebook.com/l.php?u=abc",
                    "https://facebook.com/watch/?v=abc", "https://www.instagram.com/accounts/login/",
                    "https://instagram.com.evil.test/reel/1/", "https://facebook.com@evil.test/share/v/1/",
                    "https://name@facebook.com/reel/1/", "https://facebook.com:8000/reel/1/",
                    "http://www.instagram.com/reel/1/", "https://example.org/video.mp4", "file:///tmp/video.mp4"] {
            XCTAssertNil(MetaPost(raw, uid: "alice"), raw)
        }
    }

    func testBrowserHandoffAcceptsOnlyOnePost() {
        let link = "visionapp://downloads?post=https%3A%2F%2Fm.facebook.com%2Fwatch%2F%3Fv%3D42"
        XCTAssertEqual(MetaPost.handoff(URL(string: link)!, uid: "alice")?.url.absoluteString, "https://m.facebook.com/watch/?v=42")
        for raw in [link + "&post=other", "visionapp://downloads?post=https://example.org/foo",
                    "visionapp://downloads?post=https://video.fbcdn.net/v/movie.mp4",
                    link.replacingOccurrences(of: "visionapp", with: "visioncompanion")] {
            XCTAssertNil(MetaPost.handoff(URL(string: raw)!, uid: "alice"))
        }
    }

    func testFileAndRedirectChecks() {
        XCTAssertTrue(MetaFile.accepts(URL(string: "https://video-1.xx.fbcdn.net/v/foo.mp4?oh=ab%2F12")))
        XCTAssertTrue(MetaFile.accepts(URL(string: "https://scontent.cdninstagram.com/v/abc.mov")))
        for raw in ["https://video.fbcdn.net.example.org/v/a.mp4", "https://www.facebook.com/clip.mp4",
                    "http://video.fbcdn.net/clip.mp4", "https://video.fbcdn.net:9090/v/abc.mp4",
                    "https://x@video.fbcdn.net/v/abc.mp4", "https://video.fbcdn.net/chunk23.mp4",
                    "https://scontent.cdninstagram.com/movie.mp4?byte_start=0", "https://video.fbcdn.net/a.m3u8",
                    "https://video.fbcdn.net/v/clip.mp4?range=1-100", "https://127.0.0.1/a.mp4", "blob:abc"] {
            XCTAssertFalse(MetaFile.accepts(URL(string: raw)), raw)
        }
    }

    func testRejectsSignInPagesPartialFilesAndOversizeResponses() {
        func valid(_ status: Int = 200, _ mime: String = "video/mp4", _ size: Int64 = 100, range: Bool = false) -> Bool {
            var fields = ["Content-Type": mime, "Content-Length": String(size)]
            if range { fields["Content-Range"] = "bytes 0-99/250" }
            let response = HTTPURLResponse(url: URL(string: "https://video.fbcdn.net/video.mp4")!,
                                           statusCode: status, httpVersion: "HTTP/1.1", headerFields: fields)!
            return MetaFile.acceptsResponse(response)
        }
        XCTAssertTrue(valid())
        XCTAssertFalse(valid(403))
        XCTAssertFalse(valid(200, "text/html"))
        XCTAssertFalse(valid(206))
        XCTAssertFalse(valid(range: true))
        XCTAssertFalse(valid(200, "video/mp4", MetaFile.maximumBytes + 1))
    }

    @MainActor
    func testIsolatedViewerHasNoWorkspaceScriptsOrPersistentLogin() throws {
        let post = try XCTUnwrap(MetaPost("https://www.facebook.com/reel/234/", uid: "alice"))
        let model = MetaViewerModel(post: post)
        XCTAssertFalse(model.browser.configuration.websiteDataStore.isPersistent)
        XCTAssertTrue(model.browser.configuration.userContentController.userScripts.isEmpty)
        XCTAssertFalse(model.browser === VisionWebModel().webView)
        model.close()
        XCTAssertNil(model.export)
        XCTAssertNil(model.video)
    }
}
