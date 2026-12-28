"""Vortex Meta playback. Paired profiles and anonymous recovery never share a browser."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from urllib.parse import parse_qs, urlsplit

from vortex_meta import media_details, media_url, meta_post

_HOME = {'facebook': 'https://www.facebook.com/', 'instagram': 'https://www.instagram.com/'}
_AUTH = re.compile(r'^/(?:login|accounts|checkpoint|challenge|signup|recover|reg|auth|oauth|dialog|two_step_verification)(?:[./]|$)', re.I)


def _allowed(value, provider, document=False):
    try:
        url = urlsplit(value)
        if url.scheme != 'https' or url.port not in (None, 443) or url.username is not None or url.password is not None:
            return False
        host = url.hostname or ''
        if document:
            if provider == 'facebook' and host == 'fb.watch':
                return True
            return host in {prefix + provider + '.com' for prefix in ('', 'www.', 'm.', 'mbasic.')}
        return any(host == domain or host.endswith('.' + domain) for domain in (
            'facebook.com', 'instagram.com', 'fbcdn.net', 'cdninstagram.com', 'facebook.net', 'fb.watch'))
    except ValueError:
        return False


def _identity(post):
    """Only concrete video routes supply a video ID. A post or story ID may differ."""
    url = urlsplit(post)
    if url.path.rstrip('/') in ('/watch', '/watch/live', '/video.php'):
        return parse_qs(url.query).get('v', [''])[0]
    match = re.search(r'/(?:reels?|videos)/(?:[^/]+/)?(\d+)/?$', url.path)
    return match[1] if match else ''


def _same_post(requested, current):
    """Share links may resolve to ordinary permalinks. Reject unrelated feed navigation."""
    before, after = meta_post(requested), meta_post(current)
    if not before or not after or before[0] != after[0]:
        return False
    short = urlsplit(before[1])
    if short.hostname == 'fb.watch' or short.path.startswith('/share/'):
        return True
    if before[0] == 'instagram':
        # Instagram can add the account name or switch /p/ to /reel/. Keep
        # the case-sensitive shortcode, never a feed or a second share link.
        return (not urlsplit(after[1]).path.startswith('/share/')
                and short.path.rstrip('/').split('/')[-1] == urlsplit(after[1]).path.rstrip('/').split('/')[-1])
    if _identity(before[1]):
        return _identity(before[1]) == _identity(after[1])
    actual = urlsplit(after[1])
    return (short.path.rstrip('/'), short.query) == (actual.path.rstrip('/'), actual.query)


def _matches_file(url, video_id, duration):
    # Public encoding descriptors are hints only. Never rewrite the signed address.
    if not video_id or not url or media_details(url) != (url, None):
        return False
    try:
        tag = parse_qs(urlsplit(url).query)['efg'][0]
        info = json.loads(base64.urlsafe_b64decode(tag + '==='))
        return (isinstance(info, dict) and 'progressive' in str(info.get('vencode_tag', '')).lower()
                and video_id in (str(info.get('video_id')), str(info.get('xpv_asset_id')))
                and abs(float(info.get('duration_s')) - duration) < 1)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return False


# A mobile post may assign a complete file before autoplay, then recycle the
# element. Keep only a brief, in-memory observation in the disposable tab.
# Never use a background request, a poster or a suggestion as a substitute.
_EARLY_VIDEO = r"""(() => {
  if (window !== top || location.protocol !== 'https:' ||
      !/^(?:www\.|m\.)?instagram\.com$/.test(location.hostname)) return;
  let last;
  const restricted = v => v.error || v.mediaKeys || v.webkitKeys || v.srcObject ||
    /(?:^|\s)nodownload(?:\s|$)/i.test(v.getAttribute('controlslist') || '');
  const source = v => v.currentSrc || (v.hasAttribute('src') ? v.src : '');
  const players = () => Array.from(document.querySelectorAll('video')).filter(v => {
    const b = v.getBoundingClientRect();
    return v.checkVisibility({opacityProperty:true, visibilityProperty:true}) &&
      Math.min(b.right,innerWidth) - Math.max(b.left,0) >= 120 &&
      Math.min(b.bottom,innerHeight) - Math.max(b.top,0) >= 90;
  });
  function record() {
    const list = players();
    if (!list.length) return;
    const v = list[0], src = source(v);
    if (list.length !== 1 || restricted(v) || !src.startsWith('https://') || src.length > 8192) {
      last = null;
      return;
    }
    last = {v, src, link:v.closest('a[href]')?.href, page:location.href, time:performance.now()};
  }
  Object.defineProperty(window, '__vortexPublicVideo', {value: clear => {
    if (clear) { last = null; return; }
    record();
    if (!last || performance.now() - last.time > 3000 || last.page !== location.href ||
        restricted(last.v) || (last.v.isConnected && !players().includes(last.v))) return null;
    const duration = last.v.duration;
    return {src:last.src, link:last.link, duration:Number.isFinite(duration) && duration > 0 ? duration : null};
  }});
  for (const event of ['loadstart','loadedmetadata','playing']) document.addEventListener(event, record, true);
  new MutationObserver(changes => {
    if (changes.some(e => e.target.tagName === 'VIDEO' || e.addedNodes.length)) record();
  }).observe(document, {subtree:true, childList:true, attributes:true, attributeFilter:['src']});
})()"""

# These are narrowly scoped opt-outs for public playback. Recheck the page
# and hit target together. Never click a generic Close or Log in action.
_CONTINUE_ON_WEB = r"""({page, attempted = []}) => {
  if (location.href !== page || window !== top ||
      !/^(?:www\.|m\.)?instagram\.com$/.test(location.hostname)) return 'wait';
  const text = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
  const visible = el => {
    if (el.closest('[hidden],[inert],[aria-hidden="true"]') ||
        !el.checkVisibility({opacityProperty:true, visibilityProperty:true})) return false;
    const b = el.getBoundingClientRect();
    return b.width && b.height && b.right > 0 && b.bottom > 0 && b.top < innerHeight && b.left < innerWidth;
  };
  const blocked = 'input[type=password],input[autocomplete="one-time-code"],iframe[src*="captcha" i]';
  if (Array.from(document.querySelectorAll(blocked)).some(visible)) return 'login';
  const dialog = 'dialog[open],[role="dialog"],[aria-modal="true"]';
  for (const modal of document.querySelectorAll(dialog)) {
    if (!visible(modal)) continue;
    const message = text(modal.innerText);
    if (/\b(log in to|sign in to|verification code|confirm your identity|this account is private)\b/.test(message)) return 'login';
    if (/\b(allow cookies|cookie consent|cookie preferences)\b/.test(message)) return 'blocked';
  }
  const post = url => /^\/(?!share\/)(?:[\w.]+\/)?(?:reels?|p|tv)\/([\w-]+)\/?$/.exec(url.pathname)?.[1];
  const code = post(location);
  if (!code) return 'wait';
  const samePost = u => u.protocol === 'https:' && !u.username && !u.password && !u.port &&
    /^(?:www\.|m\.)?instagram\.com$/.test(u.hostname) && post(u) === code && !u.searchParams.has('img_index');
  for (const meta of document.querySelectorAll('meta[property="og:url"],link[rel="canonical"]')) {
    if ((meta.content || meta.href) && !samePost(new URL(meta.content || meta.href, page))) return 'blocked';
  }
  const control = 'button,[role="button"],[role="link"],a[href],[tabindex="0"]';
  const pick = (node, button, allowLink) => {
    if (!button || button.form || button.closest('form,[form],[disabled],[aria-disabled="true"],[download]') ||
        !visible(node) || !visible(button)) return false;
    const link = node.closest('a') || button.closest('a');
    if (link && (!allowLink || (link.target && link.target !== '_self') || !samePost(new URL(link.href, page)))) return false;
    const b = node.getBoundingClientRect();
    const hit = document.elementFromPoint(b.left + b.width/2, b.top + b.height/2);
    return hit && button.contains(hit) && (hit === button || !hit.closest(control) || hit.closest(control) === button);
  };
  const click = (choices, name) => {
    if (choices.size !== 1 || attempted === true || (Array.isArray(attempted) && attempted.includes(name))) return 'wait';
    window.__vortexPublicVideo?.(true);
    choices.values().next().value.click();
    return name;
  };
  const body = text(document.body?.innerText);
  const promo = s => /\bnever miss a post from\s*@?[\w.]+/.test(s) &&
    s.includes('sign up for instagram to stay in the loop');
  if (promo(body)) {
    const closers = new Set();
    for (const icon of document.querySelectorAll('svg[aria-label],svg title,[aria-label="Close" i],button,[role="button"]')) {
      if (text(icon.getAttribute('aria-label') || icon.textContent) !== 'close') continue;
      const node = icon.closest('svg') || icon.querySelector('svg') || icon;
      if (text(node.getAttribute('aria-label') || 'Close') !== 'close' ||
          text(node.querySelector('title')?.textContent || 'Close') !== 'close') continue;
      const button = node.closest('button,[role="button"]');
      if (!button || !pick(node, button, false)) continue;
      if (text(button.getAttribute('aria-label') || 'Close') !== 'close' ||
          (text(button.innerText) && !/^(?:close|×|x)$/.test(text(button.innerText)))) continue;
      // Never use a Close button in a different dialog, the feed or player.
      const modal = button.closest(dialog);
      if (modal) {
        if (promo(text(modal.innerText))) closers.add(button);
      } else if (!button.closest('article,nav,header,video')) {
        for (let parent = button.parentElement; parent && parent !== document.body; parent = parent.parentElement) {
          if (promo(text(parent.innerText)) && text(parent.innerText).includes('log in')) {
            closers.add(button);
            break;
          }
        }
      }
    }
    return click(closers, 'close');
  }
  const banner = body.includes('watch this reel in the app') && body.includes('open instagram');
  const choices = new Set();
  const label = 'continue on web';
  for (const node of document.querySelectorAll(control + (banner ? ',span,div' : ''))) {
    const aria = text(node.getAttribute('aria-label'));
    if ((text(node.innerText) || aria) !== label || (aria && aria !== label)) continue;
    // Some mobile layouts attach a delegated listener to a plain text span.
    const button = node.closest(control) || (banner && !node.childElementCount && node);
    if (!button || (text(button.innerText) || text(button.getAttribute('aria-label'))) !== label ||
        text(button.getAttribute('aria-label') || label) !== label || !pick(node, button, true)) continue;
    choices.add(button);
  }
  return choices.size ? click(choices, 'continue') : (banner ? 'wait' : 'absent');
}"""

# The post can have other videos preloaded. Require one visible, unrestricted player.
# Play muted to permit ordinary inline playback.
_PLAYER = """() => {
  if (Array.from(document.querySelectorAll('input[type=password],input[autocomplete="one-time-code"]'))
      .some(el => el.checkVisibility({opacityProperty:true,visibilityProperty:true}))) return {login:true};
  const visible = Array.from(document.querySelectorAll('video')).filter(v => {
    const b = v.getBoundingClientRect();
    return !v.error && v.checkVisibility({opacityProperty:true, visibilityProperty:true}) &&
      Math.min(b.right, innerWidth) - Math.max(b.left,0) >= 120 &&
      Math.min(b.bottom,innerHeight) - Math.max(b.top,0) >= 90;
  });
  if (visible.length !== 1) return null;
  const v = visible[0];
  if (v.mediaKeys || v.webkitKeys || v.srcObject ||
      /(?:^|\\s)nodownload(?:\\s|$)/i.test(v.getAttribute('controlslist') || '')) return {blocked:true};
  if (v.paused && !v.played.length) {
    v.muted = true;
    v.play().catch(() => {});
    return null;
  }
  if (v.readyState < 2 || !v.videoWidth || !v.videoHeight ||
      !Number.isFinite(v.duration) || v.duration <= 0) return null;
  return {duration:v.duration, src:v.currentSrc, link:v.closest('a[href]')?.href,
    canonical:document.querySelector('meta[property="og:url"]')?.content ||
      document.querySelector('link[rel="canonical"]')?.href,
    files:Array.from(document.querySelectorAll(
      'meta[property="og:video"],meta[property="og:video:url"],meta[property="og:video:secure_url"]'
    )).slice(0,12).map(m => m.content),
    sources:Array.from(v.querySelectorAll('source[src]')).slice(0,12).map(s => s.src)};
}"""


def _pick(player, post, observed):
    if not player:
        return ''
    if player.get('login'):
        raise RuntimeError('login')
    if player.get('blocked'):
        raise RuntimeError('unavailable')
    requested = meta_post(post)
    if requested and requested[0] == 'instagram':
        canonical, link = player.get('canonical'), player.get('link')
        if ((canonical and not _same_post(post, canonical)) or
                (meta_post(link) and not _same_post(post, link))):
            raise RuntimeError('unavailable')
    src = player['src']
    candidate, required_mux_duration = media_details(src)
    if candidate:
        # Only a direct Instagram player can nominate a mixed-tag MP4.
        # Never trust such a descriptor in previews or captured requests.
        if required_mux_duration and (not requested or requested[0] != 'instagram'
                                      or urlsplit(requested[1]).path.startswith('/share/')):
            return ''
        return candidate
    if not src.startswith('blob:'):
        return ''
    candidates = {url for url in player['sources'] if url and media_details(url) == (url, None)}
    # On a fresh post page, accept only an exact canonical page match. A share
    # redirect or stale social preview must never identify another clip.
    if (not candidates and requested and
            (meta_post(player.get('canonical')) == requested or
             (requested[0] == 'instagram' and not urlsplit(post).path.startswith('/share/')
              and _same_post(post, player.get('canonical'))))):
        candidates = {url for url in player.get('files', []) if url and media_details(url) == (url, None)}
    if not candidates:
        video_id = _identity(post)
        anchor = meta_post(player.get('link'))
        if not video_id and anchor and anchor[0] == 'facebook':
            video_id = _identity(anchor[1])
        candidates = {url for url in observed if _matches_file(url, video_id, player['duration'])}
    return candidates.pop() if len(candidates) == 1 else ''


def _play(page, provider, post, *, with_duration=False):
    from playwright.sync_api import Error
    observed = set()

    def observe(response):
        if (len(observed) < 64 and response.status in (200, 206)
                and response.request.method == 'GET'
                and response.request.resource_type in ('media', 'fetch', 'xhr')
                and media_url(response.url)
                and response.request.frame == page.main_frame
                and response.headers.get('content-type', '').partition(';')[0].lower() == 'video/mp4'):
            observed.add(response.url)

    page.on('response', observe)
    if with_duration and provider == 'instagram':
        page.add_init_script(_EARLY_VIDEO)
    page.goto(post, wait_until='domcontentloaded', timeout=10000 if with_duration else 18000)
    started = time.monotonic()
    deadline = started + (10 if with_duration else 12)
    pinned = None
    attempted = []
    while time.monotonic() < deadline:
        current = page.url
        if _AUTH.match(urlsplit(current).path):
            raise RuntimeError('login')
        if not _allowed(current, provider, document=True) or not _same_post(pinned or post, current):
            raise RuntimeError('unavailable')
        if '/share/' not in urlsplit(current).path and urlsplit(current).hostname != 'fb.watch':
            pinned = current
        try:
            if provider == 'instagram':
                # A share token is not a shortcode. Wait for a concrete
                # permalink before activating any controls or trusting video.
                if not pinned:
                    page.wait_for_timeout(300)
                    continue
                action = page.evaluate(_CONTINUE_ON_WEB, {'page': current, 'attempted': attempted})
                if action == 'login':
                    raise RuntimeError('login')
                if action == 'blocked':
                    raise RuntimeError('unavailable')
                if action in ('continue', 'close'):
                    attempted.append(action)
                    observed.clear()
                if action != 'absent' or (not attempted and time.monotonic() - started < 1):
                    page.wait_for_timeout(300)
                    continue
            player = page.evaluate(_PLAYER)
            if with_duration and provider == 'instagram' and not player:
                player = page.evaluate('() => window.__vortexPublicVideo?.()')
        except Error as exc:
            # A click can replace the whole document, not just the modal.
            if 'Execution context was destroyed' not in str(exc):
                raise
            page.wait_for_timeout(300)
            continue
        result = _pick(player, current, observed)
        if result and page.url == current:
            return (result, player['duration']) if with_duration else result
        page.wait_for_timeout(350)
    raise RuntimeError('no_player')


def _guard(context, page, provider):
    from playwright.sync_api import Error
    context.on('page', lambda popup: popup.close())
    context.route_web_socket('**/*', lambda socket: socket.close())

    def guard(route):
        req = route.request
        if not _allowed(req.url, provider, req.is_navigation_request()):
            return route.abort()
        if req.is_navigation_request() and req.frame != page.main_frame:
            return route.abort()
        return route.continue_()

    context.route('**/*', guard)
    # Playwright's route handler sees only the first URL of a redirect chain.
    # Enforce the same restrictions on each redirected request in this tab.
    session = context.new_cdp_session(page)

    def check(event):
        allowed = _allowed(event['request']['url'], provider, event['resourceType'] == 'Document')
        try:
            if allowed:
                session.send('Fetch.continueRequest', {'requestId': event['requestId']})
            else:
                session.send('Fetch.failRequest', {'requestId': event['requestId'], 'errorReason': 'BlockedByClient'})
        except Error:
            if not page.is_closed():
                raise

    session.on('Fetch.requestPaused', check)
    session.send('Fetch.enable', {'patterns': [{'urlPattern': '*', 'requestStage': 'Request'}]})


def _instagram_upstream(authority):
    # Chromium has its own sockets. Enforce our public DNS and connected-IP
    # checks at CONNECT time as well as guarding redirects inside the page.
    from vortex_egress import connect_public
    if not re.fullmatch(r'(?:[a-z0-9-]+\.)*(?:instagram\.com|cdninstagram\.com|fbcdn\.net):443', authority):
        raise ValueError('invalid_destination')
    return connect_public(authority)


class BrowserFailure(RuntimeError):
    """A fixed diagnostic code. Never forward Playwright's command lines or URLs."""


def _launch_public(playwright, port):
    # Edge can exit at startup in Windows session 0 even when the driver is
    # healthy. Use machine-installed Chrome first and retain Edge compatibility.
    # Try a second engine only on launch failure, before opening any page.
    channels = ('chrome', 'msedge') if os.name == 'nt' else ('chrome',) if sys.platform == 'darwin' else (None,)
    failures = []
    for channel in channels:
        try:
            engine = playwright.chromium.launch(
                channel=channel, headless=True, chromium_sandbox=True, timeout=8000,
                proxy={'server': f'http://127.0.0.1:{port}', 'bypass': '<-loopback>'},
                args=['--disable-quic', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
                      '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'])
            return engine, channel or 'chromium'
        except Exception as exc:
            message = str(exc).lower()
            if isinstance(exc, FileNotFoundError) or any(s in message for s in
                    ('executable doesn', 'distribution', 'executable does not exist', 'not installed')):
                failures.append('instagram_executable')
            elif isinstance(exc, TimeoutError) or 'timeout' in message or 'timed out' in message:
                failures.append('instagram_launch_timeout')
            elif isinstance(exc, PermissionError) or 'access is denied' in message:
                failures.append('instagram_permission')
            elif channel == 'msedge' and 'exitcode=1002' in message:
                failures.append('instagram_edge_exit')
            else:
                failures.append('instagram_browser')
    raise BrowserFailure(next((f for f in failures if f != 'instagram_executable'), failures[0]))


def _public_page(engine, layout):
    try:
        context = engine.new_context(**layout, locale='en-US', accept_downloads=False, service_workers='block')
        page = context.new_page()
        _guard(context, page, 'instagram')
        return page
    except Exception:
        # The outer engine lifetime owns any partially opened context.
        raise BrowserFailure('instagram_render') from None


def _check_public_page(page, post, handshake):
    from playwright.sync_api import Error
    try:
        page.set_content('<h1>Vortex</h1>', timeout=3000)
        if page.locator('h1').inner_text(timeout=3000) != 'Vortex':
            raise BrowserFailure('instagram_render')
    except Error:
        raise BrowserFailure('instagram_render') from None
    try:
        page.goto(post, timeout=3000)
    except Error:
        if handshake.is_set():
            return
    raise BrowserFailure('instagram_relay')


def public_instagram(playwright, post, *, check_only=False):
    """Anonymous mobile playback with one desktop check if no player appeared."""
    from vortex_egress import Handler, Server
    if meta_post(post) != ('instagram', post):
        raise RuntimeError('unavailable')

    handshake = threading.Event()

    class InstagramHandler(Handler):
        def connect_upstream(self, authority):
            if check_only:
                # Offline startup probe. A real CONNECT must reach our relay,
                # which denies every destination without even resolving it.
                if authority == 'www.instagram.com:443':
                    handshake.set()
                raise ValueError('offline')
            return _instagram_upstream(authority)

    try:
        relay = Server(('127.0.0.1', 0), InstagramHandler)
    except OSError:
        raise BrowserFailure('instagram_relay') from None
    with relay:
        thread = threading.Thread(target=relay.serve_forever, daemon=True)
        thread.start()
        try:
            engine, channel = _launch_public(playwright, relay.server_address[1])
            try:
                for layout in (playwright.devices['iPhone 13'], {'viewport': {'width': 1280, 'height': 900}}):
                    page = _public_page(engine, layout)
                    try:
                        if check_only:
                            _check_public_page(page, post, handshake)
                            return channel
                        return _play(page, 'instagram', post, with_duration=True)
                    except RuntimeError as exc:
                        # Explicit login, consent, restrictions and identity
                        # failures are terminal. Only retry a missing player.
                        if str(exc) != 'no_player':
                            raise
                    finally:
                        page.context.close()
                raise RuntimeError('no_player')
            finally:
                engine.close()
        finally:
            relay.shutdown()
            thread.join()


def _sign_in(page, provider):
    page.goto(_HOME[provider], wait_until='domcontentloaded', timeout=30000)
    # Playwright's synchronous dispatcher must keep pumping network events
    # while the user signs in, including any provider verification.
    done = threading.Event()
    confirmed = []

    def prompt():
        try:
            input('Finish signing in directly in the browser, then press Enter here. ')
            confirmed.append(True)
        except EOFError:
            pass
        finally:
            done.set()

    threading.Thread(target=prompt, daemon=True).start()
    while not done.is_set():
        page.wait_for_timeout(200)
    if (not confirmed or not _allowed(page.url, provider, document=True)
            or _AUTH.match(urlsplit(page.url).path)
            or page.locator('input[type=password]').count()):
        raise RuntimeError('login')


def _run(profile, provider, post=None):
    if provider not in _HOME or (post is not None and meta_post(post) != (provider, post)):
        raise RuntimeError('unavailable')
    if os.name == 'nt':
        import ctypes
        if ctypes.windll.shell32.IsUserAnAdmin():
            raise RuntimeError('unavailable')
    elif os.geteuid() == 0:
        raise RuntimeError('unavailable')
    if profile.is_symlink() or (hasattr(profile, 'is_junction') and profile.is_junction()):
        raise RuntimeError('unavailable')
    # Enrollment only ever creates a fresh directory. An existing desktop
    # browser profile must not silently become a Vortex profile.
    marker = profile / 'vortex-provider'
    if post is None:
        profile.mkdir(mode=0o700, exist_ok=False)
    elif not marker.is_file() or marker.read_text(encoding='ascii') != provider:
        raise RuntimeError('login')

    from playwright.sync_api import sync_playwright
    channel = 'msedge' if os.name == 'nt' else 'chrome' if sys.platform == 'darwin' else None
    with sync_playwright() as playwright:
        context = playwright.chromium.launch_persistent_context(
            str(profile.resolve()), channel=channel, headless=post is not None,
            chromium_sandbox=True, accept_downloads=False, service_workers='block', timeout=8000,
            ignore_default_args=['--password-store=basic', '--use-mock-keychain', '--disable-popup-blocking'])
        try:
            page = context.pages[0] if context.pages else context.new_page()
            for other in context.pages[1:]:
                other.close()
            _guard(context, page, provider)
            if post is not None:
                return _play(page, provider, post)
            _sign_in(page, provider)
        finally:
            context.close()
    marker.write_text(provider, encoding='ascii')


def _safe(profile, provider, post=None):
    # Browser exceptions may include full navigation URLs or account information.
    try:
        return _run(profile, provider, post)
    except Exception as exc:
        reason = 'login' if type(exc) is RuntimeError and str(exc) == 'login' else 'unavailable'
    raise RuntimeError(reason)


def login(profile: Path, provider: str) -> None:
    _safe(profile, provider)


def resolve(profile: Path, provider: str, post: str) -> str:
    return _safe(profile, provider, post)
