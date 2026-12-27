// Keep even malformed and incomplete playback links out of the public queue.
// A deliberately supplied VideoDropper wrapper has its own server adapter.
function vortexIsMediaInput(value) {
  const raw = String(value || '').trim();
  const cdn = /fbcdn\.net|cdninstagram\.com/i;
  try {
    const url = new URL(raw);
    if (url.hostname === 'dl.videodropper.app' && url.protocol === 'https:' &&
        !url.username && !url.password && !url.port && url.pathname === '/' && !url.hash &&
        url.searchParams.size === 1 && url.searchParams.has('url')) {
      const file = vortexMediaURL(url.searchParams.get('url'));
      if (file && /^https:\/\/scontent(?:-[\w.-]+)?\.cdninstagram\.com\/[^?#]*\.mp4(?:\?|$)/i.test(file)) return false;
    }
    if (cdn.test(url.hostname)) return true;
  } catch { /* Also check incomplete, copied or embedded URLs. */ }
  return cdn.test(raw.replace(/%([0-9a-f]{2})/ig, (_, hex) => String.fromCharCode(parseInt(hex, 16))));
}

// Preserve the original signature byte for byte. Never turn a range or stream
// into a putative file by rewriting query fields.
function vortexMediaURL(value) {
  if (typeof value !== 'string' || value.length > 8192 ||
      !/^https:\/\/(?:[a-z0-9-]+\.)+(?:fbcdn\.net|cdninstagram\.com)(?::443)?\//i.test(value) ||
      /[#\s\\\u0000-\u001f\u007f]|%(?![a-f\d]{2})/i.test(value)) return '';
  let url, path;
  try { url = new URL(value); path = decodeURIComponent(url.pathname); } catch { return ''; }
  if (!/\/[^/]+\.(?:mp4|mov|m4v)$/i.test(path) ||
      /(?:^|[/_.-])(?:dash|hls|manifest|init|(?:seg(?:ment)?|chunk|frag(?:ment)?)\d*)(?:[/_.-]|$)/i.test(path)) return '';
  for (const [key, val] of url.searchParams) {
    if (/^(?:byte(?:start|end|range)|(?:start|end)byte|range|bytes|seg(?:ment)?|chunk|frag(?:ment)?|dash|hls|manifest)$/i.test(key.replace(/[_-]/g,''))) return '';
    if (/^(?:tag|format|type|mime|quality)$/i.test(key) && /dash|hls|audio|video[_-]?only/i.test(val)) return '';
    if (key === 'efg') {
      // Meta may mark a DASH track only inside the encoded rendition label.
      try {
        const info = JSON.parse(atob(val.replace(/-/g,'+').replace(/_/g,'/')));
        if (/dash|hls|audio|video[_-]?only/i.test(info?.vencode_tag)) return '';
      } catch { /* The field can also be opaque. */ }
    }
  }
  return value;
}

// Shared by the portable board and Vortex. Only known post routes can launch
// the viewer. Never use an extractor's error text or redirect as a link.
function vortexPost(input) {
  const raw = String(input || '').trim();
  if (!raw || raw.length > 2048 || /[\s\\\u0000-\u001f\u007f]/.test(raw)) return null;
  let url;
  try { url = new URL(/^https?:\/\//i.test(raw) ? raw : 'https://' + raw.replace(/^\/\//, '')); }
  catch { return null; }
  if (url.username || url.password || url.port || !['http:', 'https:'].includes(url.protocol)) return null;
  const host = url.hostname, path = url.pathname;
  const instagram = /^(?:www\.|m\.)?instagram\.com$/.test(host);
  const facebook = /^(?:www\.|m\.|mbasic\.)?facebook\.com$/.test(host);
  const clean = new URL('https://' + host + path);
  if (instagram) {
    if (url.searchParams.has('img_index')) return null;
    if (!/^\/(?:[\w.]+\/)?(?:reels?|p|tv)\/[\w-]+\/?$/.test(path) &&
        !/^\/share\/(?:reel\/)?[\w-]+\/?$/.test(path)) return null;
  } else if (host === 'fb.watch') {
    if (!/^\/[\w-]+\/?$/.test(path)) return null;
  } else if (facebook) {
    // Keep identifying parameters only. In particular, never open a supplied
    // login URL, OAuth callback, redirector, or tracking query.
    if (/^\/(?:watch|video\.php|watch\/live)\/?$/.test(path)) {
      const id = url.searchParams.get('v');
      if (!/^\d+$/.test(id || '')) return null;
      clean.searchParams.set('v', id);
    } else if (/^\/(?:story|permalink)\.php$/.test(path)) {
      for (const key of ['story_fbid', 'id']) {
        const value = url.searchParams.get(key);
        if (!/^[\w-]+$/.test(value || '')) return null;
        clean.searchParams.set(key, value);
      }
    } else if (!/^\/(?:share\/(?:[vrp]\/)?[\w-]+|reels?\/\d+|(?:[\w.]+\/)?(?:videos|posts)\/(?:[\w.-]+\/)?[\w-]+|groups\/[\w.]+\/(?:posts|permalink)\/[\w-]+)\/?$/.test(path)) return null;
  } else return null;
  return {provider: instagram ? 'Instagram' : 'Facebook', url: clean.href};
}

function vortexRestrictedPost(input, error) {
  // Read completed source failures only. A Vision account error, a rate
  // limit, DRM or an unrelated network failure isn't a provider login.
  if (typeof error !== 'string' || /drm|protected stream|rate.limit|limiting requests|vision account|firebase|session could not be verified/i.test(error)) return null;
  if (!/sign[ -]?in|signed[ -]in|log[ -]?in|private (?:account|post|video|media)|friends[ -]only|authentication required|denied this server access|requires verification|could not retrieve this media|did not return public media|no public (?:gallery )?media/i.test(error)) return null;
  return vortexPost(input);
}

function vortexOpenPost(post, event, onError) {
  if (typeof window.VisionNative?.openVortexPost !== 'function') return;
  event.preventDefault();
  const fail = () => onError('Could not open the private viewer. Check your Vision account and try again.');
  try { Promise.resolve(window.VisionNative.openVortexPost(post.url)).catch(fail); }
  catch { fail(); }
}
