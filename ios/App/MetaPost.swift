import Foundation

/// A public post address, never a login endpoint or an arbitrary web URL.
struct MetaPost: Identifiable {
    let id = UUID()
    let url: URL
    let uid: String
    let provider: String

    private static let facebook = ["facebook.com", "www.facebook.com", "m.facebook.com", "mbasic.facebook.com"]
    private static let instagram = ["instagram.com", "www.instagram.com", "m.instagram.com"]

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
