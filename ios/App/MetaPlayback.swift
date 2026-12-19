// Evaluated in WebKit's isolated world. Only the current visible player can
// supply a file. Never retain a previous result across navigations or reels.
enum MetaPlayback {
    static let inspect = #"""
    (() => {
      const idle = {state:'idle'}, stream = {state:'stream'};
      if (window.top !== window || document.hidden || location.protocol !== 'https:' ||
          location.port || location.username || location.password ||
          !/^(?:(?:www\.|m\.|mbasic\.)?facebook\.com|(?:www\.|m\.)?instagram\.com)$/.test(location.hostname) ||
          /^\/(?:login|accounts|checkpoint|signup|recover|reg)(?:[./]|$)/i.test(location.pathname)) return idle;

      const visible = Array.from(document.querySelectorAll('video')).filter(video => {
        if (video.error || video.readyState < 2 || !video.videoWidth || !video.videoHeight ||
            (video.paused && !video.played.length)) return false;
        if (video.checkVisibility && !video.checkVisibility({opacityProperty:true, visibilityProperty:true})) return false;
        const style = getComputedStyle(video);
        if (style.display === 'none' || style.visibility !== 'visible' || Number(style.opacity) === 0) return false;
        const box = video.getBoundingClientRect();
        const width = Math.min(innerWidth, box.right) - Math.max(0, box.left);
        const height = Math.min(innerHeight, box.bottom) - Math.max(0, box.top);
        return width >= 120 && height >= 90 && width * height >= box.width * box.height * 0.4;
      });
      const playing = visible.filter(video => !video.paused);
      const choices = playing.length ? playing : visible;
      if (!choices.length) return idle;
      if (choices.length !== 1) return {state:'ambiguous'};
      const video = choices[0];
      if (video.mediaKeys || video.webkitKeys || video.controlsList?.contains('nodownload') ||
          /(?:^|\s)nodownload(?:\s|$)/i.test(video.getAttribute('controlslist') || '')) return {state:'restricted'};
      if (video.srcObject || !Number.isFinite(video.duration) || video.duration <= 0) return stream;

      // A blob URL, playlist or byte range is not a complete portable file.
      // Never strip range parameters or rebuild a signed URL.
      const src = video.currentSrc;
      if (!src || src.length > 8192 || /[#\s\\]/.test(src)) return stream;
      let url, path;
      try { url = new URL(src); path = decodeURIComponent(url.pathname); } catch { return stream; }
      if (url.protocol !== 'https:' || url.username || url.password || url.port ||
          !/^(?:[a-z0-9-]+\.)+(?:fbcdn\.net|cdninstagram\.com)$/.test(url.hostname) ||
          !/\/[^/]+\.(?:mp4|mov|m4v)$/i.test(path) ||
          /(?:^|[/_.-])(?:dash|hls|manifest|init|(?:seg(?:ment)?|chunk|frag(?:ment)?)\d*)(?:[/_.-]|$)/i.test(path)) return stream;
      for (const key of url.searchParams.keys()) {
        if (/^(?:byte(?:start|end|range)|(?:start|end)byte|range|bytes|seg(?:ment)?|chunk|frag(?:ment)?|dash|manifest)$/i.test(key.replace(/[_-]/g,''))) return stream;
      }
      return {state:'ready', url:src, width:video.videoWidth, height:video.videoHeight, duration:video.duration};
    })()
    """#
}
