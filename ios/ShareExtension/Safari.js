// Safari loads the generated copy for Share → Vortex. Keep all state local
// to this invocation so a previous video cannot follow the user to a new tab.
var ExtensionPreprocessingJS = new (class {
  run(request) {
    const result = {vortexSafari: 1, page: '', state: 'idle'};
    try {
      if (window.top === window) {
        result.page = location.href;
        // Never fall back to public submission for a Meta player or media host.
        if (/(?:^|\.)(?:facebook\.com|instagram\.com|fb\.watch|fbcdn\.net|cdninstagram\.com)\.?$/i.test(location.hostname)) {
          const playback = __VORTEX_PLAYBACK_INSPECT__;
          Object.assign(result, playback);
        } else {
          result.state = 'page';
        }
      }
    } catch {
      // Return a completed, non-downloadable result if the page is changing.
      result.state = 'idle';
    }
    request.completionFunction(result);
  }
})();
