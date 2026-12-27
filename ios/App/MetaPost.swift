import Foundation

/// A public post address, never a login endpoint or an arbitrary web URL.
struct MetaPost: Identifiable {
    let id = UUID()
    let url: URL
    let uid: String
    let provider: String

    private static let facebook = ["facebook.com", "www.facebook.com", "m.facebook.com", "mbasic.facebook.com"]
    private static let instagram = ["instagram.com", "www.instagram.com", "m.instagram.com"]

    // Compare the actual post, not a username, tracking query or the last
    // component of an arbitrary redirect. A share token isn't a shortcode.
    func matchesInstagramPost(_ page: URL?) -> Bool {
        guard provider == "Instagram", let page, let host = Self.browserHost(page),
              Self.instagram.contains(host),
              URLComponents(url: page, resolvingAgainstBaseURL: false)?.queryItems?.contains(where: { $0.name == "img_index" }) != true else { return false }
        func identity(_ value: URL) -> String? {
            let path = value.path
            guard path.range(of: #"^/(?:accounts|challenge|checkpoint|consent|login|signup|auth|oauth|reg)(?:[./]|$)"#,
                             options: [.regularExpression, .caseInsensitive]) == nil else { return nil }
            if path.hasPrefix("/share/") { return path }
            guard path.range(of: #"^/(?:[\w.]+/)?(?:reels?|p|tv)/[\w-]+/?$"#, options: .regularExpression) != nil else { return nil }
            return value.lastPathComponent
        }
        guard let requested = identity(url) else { return false }
        return requested == identity(page)
    }

    func resolvedInstagramShare(_ destination: URL?) -> MetaPost? {
        guard provider == "Instagram", url.path.hasPrefix("/share/"),
              let destination, let resolved = MetaPost(destination.absoluteString, uid: uid),
              !resolved.url.path.hasPrefix("/share/"), resolved.matchesInstagramPost(destination) else { return nil }
        return resolved
    }

    static func browserHost(_ url: URL?) -> String? {
        guard let url, let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              parts.scheme?.lowercased() == "https", let host = parts.host?.lowercased(),
              parts.user == nil, parts.password == nil, (parts.port ?? 443) == 443,
              facebook.contains(host) || instagram.contains(host) || host == "fb.watch" else { return nil }
        return host
    }

    // An external link may prefill a post. It never initiates a network
    // request, sign-in, or download without the user's next tap.
    static func handoff(_ url: URL, uid: String) -> MetaPost? {
        guard let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              parts.scheme == "visionapp", parts.host == "downloads", parts.path.isEmpty,
              parts.user == nil, parts.password == nil, parts.port == nil, parts.fragment == nil,
              let items = parts.queryItems, items.count == 1, items[0].name == "post",
              let raw = items[0].value else { return nil }
        return MetaPost(raw, uid: uid)
    }

    init?(_ input: String, uid: String) {
        guard !uid.isEmpty, input.utf8.count <= 2048, !input.contains("\\"),
              var parts = URLComponents(string: input), let original = parts.url,
              let host = Self.browserHost(original) else { return nil }
        let path = parts.percentEncodedPath
        func matches(_ pattern: String) -> Bool { path.range(of: pattern, options: .regularExpression) != nil }
        var keep: [URLQueryItem] = []
        if Self.instagram.contains(host) {
            // A specific carousel item cannot be replaced by the first Reel.
            guard !(parts.queryItems ?? []).contains(where: { $0.name == "img_index" }) else { return nil }
            guard matches(#"^/(?:[\w.]+/)?(?:reels?|p|tv)/[\w-]+/?$"#) ||
                    matches(#"^/share/(?:reel/)?[\w-]+/?$"#) else { return nil }
        } else if host == "fb.watch" {
            guard matches(#"^/[\w-]+/?$"#) else { return nil }
        } else if matches(#"^/(?:watch|video\.php|watch/live)/?$"#) {
            guard let item = parts.queryItems?.first(where: { $0.name == "v" }),
                  item.value?.range(of: "^[0-9]+$", options: .regularExpression) != nil else { return nil }
            keep = [item]
        } else if matches(#"^/(?:story|permalink)\.php$"#) {
            for key in ["story_fbid", "id"] {
                guard let item = parts.queryItems?.first(where: { $0.name == key }),
                      item.value?.range(of: "^[a-zA-Z0-9_-]+$", options: .regularExpression) != nil else { return nil }
                keep.append(item)
            }
        } else {
            guard matches(#"^/(?:share/(?:[vrp]/)?[\w-]+|reels?/\d+|(?:[\w.]+/)?(?:videos|posts)/(?:[\w.-]+/)?[\w-]+|groups/[\w.]+/(?:posts|permalink)/[\w-]+)/?$"#) else { return nil }
        }
        parts.queryItems = keep.isEmpty ? nil : keep
        parts.fragment = nil
        guard let clean = parts.url else { return nil }
        self.url = clean
        self.uid = uid
        provider = Self.instagram.contains(host) ? "Instagram" : "Facebook"
    }
}

/// Safari's share payload is untrusted input. Keep the temporary playback
/// address separate from the only link eligible for a public lookup.
struct SafariPost {
    struct Video {
        let url: URL
        let duration: Double
        let width: Int
        let height: Int
    }
    let provider: String
    let uid: String
    let publicPost: URL?
    let video: Video?
    let message: String

    static func handles(_ url: URL) -> Bool {
        guard let host = url.host?.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: ".")) else { return false }
        return ["facebook.com", "instagram.com", "fb.watch", "fbcdn.net", "cdninstagram.com"]
            .contains { host == $0 || host.hasSuffix("." + $0) }
    }

    init?(page: URL, result: [String: Any], uid: String) {
        guard !uid.isEmpty, let host = MetaPost.browserHost(page) else { return nil }
        self.uid = uid
        provider = host.hasSuffix("instagram.com") ? "Instagram" : "Facebook"
        let state = result["state"] as? String
        if state == "ready", result["vortexSafari"] as? Int == 1,
           result["page"] as? String == page.absoluteString, host != "fb.watch",
           page.path.range(of: #"^/(?:login|accounts|checkpoint|signup|recover|reg)(?:[./]|$)"#,
                           options: [.regularExpression, .caseInsensitive]) == nil,
           let raw = result["url"] as? String, raw.utf8.count <= 8192,
           let url = URL(string: raw), MetaFile.accepts(url),
           let duration = result["duration"] as? Double, duration.isFinite, duration > 0, duration < 115200,
           let width = result["width"] as? Int, width > 0,
           let height = result["height"] as? Int, height > 0 {
            video = Video(url: url, duration: duration, width: width, height: height)
            publicPost = nil
            message = "\(width) × \(height) · \(Int(duration.rounded())) s\nSave only with permission. This video saves directly to Photos on this device."
            return
        }
        video = nil
        let post = MetaPost(page.absoluteString, uid: uid)
        publicPost = (state == "idle" || state == "stream" || result.isEmpty) ? post?.url : nil
        switch state {
        case "restricted": message = "This player restricts downloading."
        case "stream": message = "This player doesn’t offer a complete video file. Check the post’s own download options."
        case "ambiguous": message = "Open just the video you want, play it, then tap Share and choose Vortex again."
        default: message = "Sign in on the post in Safari, play the video, then tap Safari’s Share button and choose Vortex."
        }
    }
}

/// Validate the detected file again in native code and on every redirect.
/// Its signed query must stay byte-for-byte intact and inside this viewer.
enum MetaFile {
    static let maximumBytes: Int64 = 2 * 1024 * 1024 * 1024

    static func accepts(_ url: URL?) -> Bool {
        guard let url, url.absoluteString.utf8.count <= 8192,
              let parts = URLComponents(url: url, resolvingAgainstBaseURL: false),
              parts.scheme?.lowercased() == "https", let host = parts.host?.lowercased(),
              host.range(of: #"^(?:[a-z0-9-]+\.)+(?:fbcdn\.net|cdninstagram\.com)$"#, options: .regularExpression) != nil,
              parts.user == nil, parts.password == nil, (parts.port ?? 443) == 443, parts.fragment == nil,
              ["mp4", "m4v", "mov"].contains(url.pathExtension.lowercased()),
              parts.path.lowercased().range(of: #"(?:^|[/_.-])(?:dash|hls|manifest|init|(?:seg(?:ment)?|chunk|frag(?:ment)?)\d*)(?:[/_.-]|$)"#, options: .regularExpression) == nil else { return false }
        let denied = ["bytestart", "byteend", "byterange", "startbyte", "endbyte", "range", "bytes",
                      "seg", "segment", "chunk", "frag", "fragment", "dash", "manifest"]
        return !(parts.queryItems ?? []).contains {
            denied.contains($0.name.lowercased().filter { $0 != "_" && $0 != "-" })
        }
    }

    static func acceptsResponse(_ response: URLResponse) -> Bool {
        guard let http = response as? HTTPURLResponse, http.statusCode == 200,
              accepts(http.url), http.value(forHTTPHeaderField: "Content-Range") == nil,
              http.expectedContentLength != 0, http.expectedContentLength <= maximumBytes else { return false }
        return ["video/mp4", "video/quicktime", "video/x-m4v", "application/octet-stream"].contains(http.mimeType?.lowercased() ?? "")
    }
}
