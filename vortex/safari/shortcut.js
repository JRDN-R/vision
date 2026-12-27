// Vortex Safari • Run JavaScript on Webpage
// Show a link in this tab only. Safari handles the download when you choose it.
(async () => {
  try {
    if (window.top !== window || location.protocol !== 'https:' ||
        location.port || location.username || location.password ||
        !/^(?:(?:www\.|m\.|mbasic\.)?facebook\.com|(?:www\.|m\.)?instagram\.com)$/.test(location.hostname)) return;

    // A second invocation replaces any previous result, including after a swipe.
    document.querySelector('div[data-vortex-safari="video-link"]')?.remove();
    if (!document.body || /^\/(?:login|accounts|checkpoint|signup|recover|reg|auth|oauth|dialog)(?:[./]|$)/i.test(location.pathname)) return;

    const original = location.href;
    const inspect = () => (() => {
      const idle = {state:'idle'}, stream = {state:'stream'};
      if (window.top !== window || location.protocol !== 'https:' ||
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
    })();
    const continueOnWeb = () => (() => {
      if (window.top !== window || location.protocol !== 'https:' ||
          location.port || location.username || location.password ||
          !/^(?:www\.|m\.)?instagram\.com$/.test(location.hostname) ||
          !/^\/(?:(?:[\w.]+\/)?(?:reels?|p|tv)|share(?:\/reel)?)\/[\w-]+\/?$/.test(location.pathname) ||
          /^\/(?:login|accounts|checkpoint|challenge|signup|consent|auth|oauth|reg)(?:[./]|$)/i.test(location.pathname)) return false;
      if (document.querySelector('input[type=password],input[autocomplete="one-time-code"]')) return false;
      const normalize = text => (text || '').replace(/\s+/g, ' ').trim().toLowerCase();
      const choices = Array.from(document.querySelectorAll('button,a,[role="button"],[role="link"]')).filter(el => {
        if (el.form || el.closest('form,[hidden],[inert],[aria-hidden="true"],[aria-disabled="true"]') ||
            el.matches(':disabled') || el.hasAttribute('download')) return false;
        const label = normalize(el.innerText || el.textContent);
        const aria = normalize(el.getAttribute('aria-label'));
        if ((label || aria) !== 'continue on web' || (aria && aria !== 'continue on web')) return false;
        const anchor = el.closest('a');
        if (anchor && anchor.hasAttribute('href')) {
          let dest;
          try { dest = new URL(anchor.getAttribute('href'), location.href); } catch { return false; }
          if (dest.origin !== location.origin || dest.username || dest.password ||
              dest.pathname.replace(/\/$/, '') !== location.pathname.replace(/\/$/, '') ||
              (anchor.target && anchor.target !== '_self')) return false;
        }
        if (el.checkVisibility && !el.checkVisibility({opacityProperty:true, visibilityProperty:true})) return false;
        const style = getComputedStyle(el), box = el.getBoundingClientRect();
        if (style.visibility !== 'visible' || style.display === 'none' || Number(style.opacity) === 0 ||
            box.width <= 0 || box.height <= 0) return false;
        const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        return hit && el.contains(hit);
      });
      if (choices.length !== 1) return false;
      choices[0].click();
      return true;
    })();
    let playback = inspect();
    const host = document.createElement('div');
    host.dataset.vortexSafari = 'video-link';
    document.body.appendChild(host);
    if (playback.state === 'idle' && continueOnWeb()) {
      // Leave the player visible and give it up to three seconds to start.
      const until = Date.now() + 3000;
      while (Date.now() < until) {
        await new Promise(resolve => setTimeout(resolve, 150));
        if (!host.isConnected || location.href !== original || window.top !== window) {
          host.remove();
          return;
        }
        playback = inspect();
        if (playback.state !== 'idle') break;
      }
    }
    const root = host.attachShadow({mode: 'closed'});
    const dialog = document.createElement('dialog');
    dialog.setAttribute('aria-label', 'Vortex Safari');
    Object.assign(dialog.style, {
      boxSizing: 'border-box', width: 'min(340px, 92vw)', padding: '20px',
      border: '1px solid #46504d', borderRadius: '18px', background: '#191d1e',
      color: '#f2f0eb', font: '16px/1.45 system-ui', textAlign: 'center'
    });
    function add(tag, text) {
      const item = document.createElement(tag);
      item.textContent = text;
      dialog.appendChild(item);
      return item;
    }
    add('strong', 'Vortex Safari');
    if (playback.state === 'ready') {
      add('p', playback.width + ' × ' + playback.height + ' · ' + Math.round(playback.duration) + ' s');
      const link = add('a', 'Hold to save video');
      link.href = playback.url;
      link.rel = 'noopener noreferrer';
      link.target = '_blank';
      Object.assign(link.style, {
        display: 'block', padding: '14px', borderRadius: '10px', fontWeight: '600',
        webkitTouchCallout: 'default', color: '#751e18', background: '#d1baa2'
      });
      add('p', 'Touch and hold the link, then choose Download Linked File. Only save videos you have permission to copy.');
    } else {
      const messages = {
        restricted: 'This player restricts downloads.',
        ambiguous: 'Play just one video, then run Vortex Safari again.',
        stream: 'This player doesn’t provide a complete video file. Check the post’s own download options.',
        idle: 'Play the video, leave full screen and run Vortex Safari again while the video is visible.'
      };
      add('p', messages[playback.state] || messages.idle);
    }
    // Native controls keep working after the Shortcuts action finishes.
    const form = add('form', '');
    form.method = 'dialog';
    const close = document.createElement('button');
    close.type = 'submit';
    close.textContent = 'Close';
    Object.assign(close.style, {
      padding: '10px 24px', font: 'inherit', border: '1px solid #68716f',
      borderRadius: '10px', color: 'inherit', background: 'transparent'
    });
    form.appendChild(close);
    dialog.addEventListener('close', () => host.remove(), {once: true});
    root.appendChild(dialog);
    dialog.showModal();
  } finally {
    completion();
  }
})();
