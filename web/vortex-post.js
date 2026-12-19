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
