// Evaluated in WebKit's isolated world. Only the current visible player can
// supply a file. Never retain a previous result across navigations or reels.
enum MetaPlayback {
    // Instagram uses both a mobile web choice and a dismissible signup
    // invitation. Inspect the visible control, not the generated CSS classes.
    static let continueOnWeb = #"""
    (() => {
      if (window.top !== window || document.hidden || location.protocol !== 'https:' ||
          location.port || location.username || location.password ||
          !/^(?:www\.|m\.)?instagram\.com$/.test(location.hostname) ||
          !/^\/(?:(?:[\w.]+\/)?(?:reels?|p|tv)|share(?:\/reel)?)\/[\w-]+\/?$/.test(location.pathname) ||
          /^\/(?:login|accounts|checkpoint|challenge|signup|consent|auth|oauth|reg)(?:[./]|$)/i.test(location.pathname) ||
          new URL(location.href).searchParams.has('img_index') || !document.body) return false;
      const normalize = text => (text || '').replace(/[\u200b-\u200f\ufeff]/g, '').replace(/\s+/g, ' ').trim().toLowerCase();
      const shown = el => {
        if (!el || el.closest('[hidden],[inert],[aria-hidden="true"]') ||
            (el.checkVisibility && !el.checkVisibility({opacityProperty:true,visibilityProperty:true}))) return false;
        const style = getComputedStyle(el), b = el.getBoundingClientRect();
        return style.visibility === 'visible' && style.display !== 'none' && Number(style.opacity) > 0 &&
          Math.min(b.right,innerWidth) > Math.max(0,b.left) && Math.min(b.bottom,innerHeight) > Math.max(0,b.top);
      };
      if ([...document.querySelectorAll('input[type=password],input[autocomplete="one-time-code"]')].some(shown)) return false;
      const control = 'button,a,[role="button"],[role="link"]';
      const safe = el => {
        if (!el || el.form || el.closest('form,[disabled],[aria-disabled="true"],[download],input,textarea,[contenteditable="true"]')) return false;
        const anchor = el.closest('a[href]');
        if (!anchor) return true;
        let dest;
        try { dest = new URL(anchor.getAttribute('href'), location.href); } catch { return false; }
        return dest.origin === location.origin && !dest.username && !dest.password &&
          dest.pathname.replace(/\/$/, '') === location.pathname.replace(/\/$/, '') &&
          !dest.searchParams.has('img_index') && (!anchor.target || anchor.target === '_self');
      };
      const hit = (el, target) => {
        if (!shown(el) || !safe(target)) return false;
        const b = el.getBoundingClientRect();
        const pointed = document.elementFromPoint((Math.max(0,b.left)+Math.min(innerWidth,b.right))/2,
                                                 (Math.max(0,b.top)+Math.min(innerHeight,b.bottom))/2);
        return pointed && target.contains(pointed) && safe(pointed);
      };
      const candidates = new Set();
      const label = 'continue on web';
      // A single React control may have multiple nested roles, or no role.
      // Prefer the innermost text so delegated click handlers receive the tap.
      for (const el of document.querySelectorAll('button,a,[role="button"],[role="link"],span,div,[aria-label]')) {
        const aria = normalize(el.getAttribute('aria-label'));
        if (aria && aria !== label) continue;
        if (!aria && el.childElementCount > 5) continue;
        const words = normalize(el.textContent);
        if ((words || aria) !== label) continue;
        const target = el.closest(control) || el;
        const targetName = normalize(target.getAttribute('aria-label'));
        if ((targetName && targetName !== label) || !safe(el) || !hit(el, target)) continue;
        if (!el.closest(control) && !el.closest('header,nav,[role=banner]') &&
            !/watch this reel in the app|open instagram/.test(normalize(document.body.innerText)) &&
            getComputedStyle(el).cursor !== 'pointer') continue;
        candidates.add(target);
      }
      // Only the close button of Instagram's optional signup invitation.
      // Never dismiss a player, a credential form, or an unrelated dialog.
      for (const icon of document.querySelectorAll('svg[aria-label="Close" i],button[aria-label="Close" i],[role="button"][aria-label="Close" i]')) {
        const target = icon.closest('button,[role="button"]');
        if (!target || !shown(icon) || !safe(target) || !hit(target, target) || target.closest('a[href]')) continue;
        const name = normalize(target.getAttribute('aria-label') || target.innerText);
        if (name && name !== 'close') continue;
        for (let box = target.parentElement; box && box !== document.body; box = box.parentElement) {
          const dialog = box.matches('[role="dialog"],[aria-modal="true"],dialog');
          if (box.querySelector('video,article,main')) break;
          const text = normalize(box.innerText);
          // Adjacent buttons can read as "Sign upLog in" in innerText.
          const hasLogin = () => [...box.querySelectorAll(control)].some(el =>
            shown(el) && normalize(el.innerText || el.getAttribute('aria-label')) === 'log in');
          if (/never miss a post from /.test(text) && /sign up for instagram to stay in the loop/.test(text) &&
              /\bsign up\b/.test(text) && (/\blog in\b/.test(text) || hasLogin()) &&
              !/confirm your identity|verification code|security code|enter your password/.test(text)) {
            candidates.add(target);
            break;
          }
          if (dialog) break;
        }
      }
      const choices = [...candidates].filter(el => ![...candidates].some(other => el !== other && el.contains(other)));
      if (choices.length !== 1) return false;
      choices[0].click();
      return true;
    })()
    """#

    // A scripted click need not grant autoplay. Give the newly revealed,
    // unambiguous player one silent start. The normal probe still validates it.
    static let playInline = #"""
    (() => {
      if (window !== top || document.hidden || location.protocol !== 'https:' ||
          !/^(?:www\.|m\.)?instagram\.com$/.test(location.hostname) ||
          !/^\/(?:(?:[\w.]+\/)?(?:reels?|p|tv)|share(?:\/reel)?)\/[\w-]+\/?$/.test(location.pathname) ||
          /^\/(?:login|accounts|checkpoint|challenge|signup|consent|auth|oauth|reg)(?:[./]|$)/i.test(location.pathname)) return false;
      if ([...document.querySelectorAll('input[type=password],input[autocomplete="one-time-code"]')].some(el =>
          el.getClientRects().length && getComputedStyle(el).visibility === 'visible' &&
          (!el.checkVisibility || el.checkVisibility({opacityProperty:true,visibilityProperty:true})))) return false;
      const visible = Array.from(document.querySelectorAll('video')).filter(v => {
        const b = v.getBoundingClientRect();
        if (Math.min(innerWidth, b.right) - Math.max(0, b.left) < 120 ||
            Math.min(innerHeight, b.bottom) - Math.max(0, b.top) < 90) return false;
        return !v.checkVisibility || v.checkVisibility({opacityProperty:true, visibilityProperty:true});
      });
      if (visible.length !== 1) return false;
      const v = visible[0];
      if (!v.paused || v.played.length || v.error || v.mediaKeys || v.webkitKeys || v.srcObject ||
          (!v.currentSrc && !v.getAttribute('src') && !v.querySelector('source[src]')) || /(?:^|\s)nodownload(?:\s|$)/i.test(v.getAttribute('controlslist') || '')) return false;
      v.muted = true;
      v.playsInline = true;
      v.play().catch(() => {});
      return true;
    })()
    """#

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
