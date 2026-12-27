// Safari loads the generated copy for Share → Vortex. Keep all state local
// to this invocation so a previous video cannot follow the user to a new tab.
var ExtensionPreprocessingJS = new (class {
  async run(request) {
    const result = {vortexSafari: 1, page: '', state: 'idle'};
    try {
      if (window.top === window) {
        result.page = location.href;
        // Never fall back to public submission for a Meta player or media host.
        if (/(?:^|\.)(?:facebook\.com|instagram\.com|fb\.watch|fbcdn\.net|cdninstagram\.com)\.?$/i.test(location.hostname)) {
          const inspect = () => __VORTEX_PLAYBACK_INSPECT__;
          let playback = inspect();
          if (playback.state === 'idle' && __VORTEX_CONTINUE_ON_WEB__) {
            // Tap once, then wait briefly for Instagram to replace the preview.
            const until = Date.now() + 3000;
            while (Date.now() < until) {
              await new Promise(resolve => setTimeout(resolve, 150));
              if (location.href !== result.page || window.top !== window) {
                result.state = 'changed';
                return;
              }
              playback = inspect();
              if (playback.state !== 'idle') break;
            }
          }
          Object.assign(result, playback);
        } else {
          result.state = 'page';
        }
      }
    } catch {
      // Return a completed, non-downloadable result if the page is changing.
      result.state = 'idle';
    } finally {
      request.completionFunction(result);
    }
  }
})();
