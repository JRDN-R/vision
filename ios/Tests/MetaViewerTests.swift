import XCTest
import WebKit
import UIKit
@testable import Vision

/// Hosted tests must give WebKit a visible viewport. A zero-sized or detached
/// view can pause the document before the JavaScript bridge runs on a cold boot.
@MainActor
func mountTestBrowser(_ web: WKWebView) async throws {
    let deadline = Date().addingTimeInterval(15)
    repeat {
        for scene in UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }) {
            guard let window = scene.keyWindow, !window.isHidden, !window.bounds.isEmpty else { continue }
            web.frame = window.bounds.inset(by: window.safeAreaInsets)
            window.addSubview(web)
            web.layoutIfNeeded()
            return
        }
        try await Task.sleep(for: .milliseconds(100))
    } while Date() < deadline
    throw NSError(domain: "VisionWebKitTests", code: 1,
                  userInfo: [NSLocalizedDescriptionKey: "WebKit test host did not present an iPhone window."])
}

final class MetaViewerTests: XCTestCase {
    @MainActor
    func testInstagramHeaderInPrivateAndAutomaticViewer() async throws {
        let prompt = """
        <header style="display:flex;justify-content:space-between;padding:12px">
          <strong>Instagram</strong><span id="exit" dir="auto">Continue&nbsp;on web</span>
        </header>
        <p style="margin-top:120px">Watch this reel in the app</p>
        <button>Open Instagram</button><button>Sign up</button>
        """
        for automatic in [false, true] {
            try await checkInstagramViewer(prompt: prompt, automatic: automatic)
        }
    }

    @MainActor
    func testInstagramSignupReminderInAutomaticViewer() async throws {
        try await checkInstagramViewer(prompt: """
        <div style="position:fixed;inset:12% 8%;background:white;padding:20px">
          <div role="button" tabindex="0" id="exit" style="position:absolute;right:12px;top:12px">
            <div><svg aria-label="Close" role="img" width="18" height="18" viewBox="0 0 24 24">
              <title>Close</title><polyline points="3,3 12,12 21,21" stroke="black"/>
              <line x1="3" y1="21" x2="21" y2="3" stroke="black"/>
            </svg></div>
          </div>
          <h2>Never miss a post from samplecoffee</h2>
          <p>Sign up for Instagram to stay in the loop.</p>
          <button>Sign up</button><button>Log in</button>
        </div>
        """, automatic: true)
    }

    @MainActor
    private func checkInstagramViewer(prompt: String, automatic: Bool) async throws {
        let post = try XCTUnwrap(MetaPost("https://www.instagram.com/reel/Ab_12/", uid: "alice"))
        let model = MetaViewerModel(post: post, automatic: automatic, currentUID: { "alice" })
        let web = model.browser
        XCTAssertTrue(web.customUserAgent?.contains(" Mobile/15E148 Safari/") == true)
        defer { model.close(); web.removeFromSuperview() }
        try await mountTestBrowser(web)
        let html = """
        <!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">
        <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
        <body><input type="password" hidden><div id="prompt">\(prompt)</div>
        <script>
          document.body.dataset.clicks = '';
          document.addEventListener('click', event => {
            document.body.dataset.clicks += event.target.closest('#exit') ? 'exit' : 'wrong';
            if (!event.target.closest('#exit')) return;
            document.getElementById('prompt').remove();
            const video = document.createElement('video');
            video.style.cssText = 'display:block;width:180px;height:240px';
            document.body.append(video);
          });
        </script></body>
        """
        // Exercise the model's real navigation delegate and polling loop without
        // loading Instagram. The page and isolated world share DOM attributes.
        web.loadSimulatedRequest(URLRequest(url: post.url), responseHTML: html)
        let deadline = Date().addingTimeInterval(30)
        var clicked = ""
        repeat {
            try await Task.sleep(for: .milliseconds(100))
            guard !web.isLoading, web.url == post.url else { continue }
            await model.poll()
            clicked = try await web.evaluateJavaScript("document.body.dataset.clicks || ''") as? String ?? ""
        } while clicked.isEmpty && Date() < deadline
        guard clicked == "exit" else {
            let layout = try await web.evaluateJavaScript("""
            (() => {
              const target = document.getElementById('exit');
              if (!target) return 'missing exit';
              const b = target.getBoundingClientRect(), icon = target.querySelector('svg');
              return JSON.stringify([innerWidth,innerHeight,b.x,b.y,b.width,b.height,document.hidden,
                target.innerText,target.parentElement.innerText, target.checkVisibility?.(), icon?.checkVisibility?.(),
                document.elementFromPoint(b.x+b.width/2,b.y+b.height/2)?.tagName]);
            })()
            """)
            let active = web.window?.windowScene?.activationState == .foregroundActive
            XCTFail("Offline prompt failed: click=\(clicked), active=\(active), automatic=\(automatic), status=\(model.status), layout=\(layout)")
            return
        }

        // Override media metadata only in the same isolated world as the probe.
        // No player src is assigned and no file, network or Photos API is used.
        _ = try await web.evaluateJavaScript("""
        (() => {
          const video = window.fixtureVideo = document.querySelector('video');
          for (const [key, value] of Object.entries({readyState:4, videoWidth:720, videoHeight:1280,
              paused:false, duration:10, currentSrc:'https://scontent.cdninstagram.com/fixture.mp4'}))
            Object.defineProperty(video, key, {value});
          return true;
        })()
        """, in: nil, contentWorld: .defaultClient)
        for _ in 0..<20 {
            await model.poll()
            if model.video != nil { break }
            try await Task.sleep(for: .milliseconds(100))
        }
        XCTAssertEqual(model.video?.url.absoluteString, "https://scontent.cdninstagram.com/fixture.mp4")
        XCTAssertEqual(model.video?.duration, 10)
        XCTAssertFalse(model.busy)
        XCTAssertNil(model.export)
    }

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
        for error in ["Instagram did not offer one complete video on the server.",
                      "The server could not start its Instagram browser.",
                      "The server could not start its Instagram browser. The protected network relay failed its startup check.",
                      "Instagram did not return a downloadable stream to FUPCJ Server."] {
            record.lastError = error
            XCTAssertNotNil(InstagramRecovery.candidate(record, uid: "alice"))
        }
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

    func testShareResolutionPinsOneInstagramPermalink() throws {
        let share = try XCTUnwrap(MetaPost("https://www.instagram.com/share/reel/link/", uid: "alice"))
        let reel = try XCTUnwrap(share.resolvedInstagramShare(URL(string: "https://www.instagram.com/reel/ABC_9/")))
        XCTAssertTrue(reel.matchesInstagramPost(URL(string: "https://www.instagram.com/reel/ABC_9/?l=1")))
        XCTAssertTrue(reel.matchesInstagramPost(URL(string: "https://www.instagram.com/author/reel/ABC_9/")))
        XCTAssertNil(reel.resolvedInstagramShare(URL(string: "https://www.instagram.com/reel/OTHER/")))
        for value in ["https://www.instagram.com/share/reel/other/", "https://www.instagram.com/accounts/login/",
                      "https://www.instagram.com/p/ABC_9/?img_index=3", "https://www.facebook.com/reel/ABC_9/",
                      "https://instagram.com.invalid/reel/ABC_9/"] {
            XCTAssertNil(share.resolvedInstagramShare(URL(string: value)))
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
        XCTAssertTrue(model.browser.customUserAgent?.isEmpty ?? true)
        XCTAssertFalse(model.browser.configuration.websiteDataStore.isPersistent)
        XCTAssertTrue(model.browser.configuration.userContentController.userScripts.isEmpty)
        XCTAssertFalse(model.browser === VisionWebModel().webView)
        model.close()
        XCTAssertNil(model.export)
        XCTAssertNil(model.video)
    }
}
