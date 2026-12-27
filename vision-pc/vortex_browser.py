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

from vortex_meta import media_url, meta_post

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
    if not video_id or not media_url(url):
        return False
    try:
        tag = parse_qs(urlsplit(url).query)['efg'][0]
        info = json.loads(base64.urlsafe_b64decode(tag + '==='))
        return (isinstance(info, dict) and 'progressive' in str(info.get('vencode_tag', '')).lower()
                and video_id in (str(info.get('video_id')), str(info.get('xpv_asset_id')))
                and abs(float(info.get('duration_s')) - duration) < 1)
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        return False


# Check only the optional app promotion on the already verified Instagram post.
# Never click other links, dialog actions, or login/verification controls. A
# single evaluation checks identity, visibility and hit-testing before acting.
_CONTINUE_ON_WEB = r"""({page, attempted}) => {
  if (location.href !== page || window !== top) return 'wait';
  if (document.querySelector('input[type=password],input[autocomplete="one-time-code"],iframe[src*="captcha" i]'))
    return 'login';
  const text = s => (s || '').replace(/\s+/g, ' ').trim().toLowerCase();
  for (const modal of document.querySelectorAll('dialog[open],[role="dialog"],[aria-modal="true"]')) {
    if (!modal.checkVisibility({opacityProperty:true,visibilityProperty:true})) continue;
    const message = text(modal.innerText);
    if (/\b(log in to|sign in to|verification code|confirm your identity)\b/.test(message)) return 'login';
    if (/\b(allow cookies|cookie consent)\b/.test(message)) return 'blocked';
  }
  const label = 'continue on web';
  const matches = Array.from(document.querySelectorAll('button,a[href],[role="button"],[role="link"]'))
    .filter(el => {
      if (el.form || el.closest('form,[form],[inert],[hidden],[aria-hidden="true"],[aria-disabled="true"]') ||
          el.matches(':disabled') || el.hasAttribute('download') ||
          !el.checkVisibility({opacityProperty:true,visibilityProperty:true})) return false;
      const title = text(el.innerText), aria = text(el.getAttribute('aria-label'));
      if ((title || aria) !== label || (aria && aria !== label)) return false;
      const box = el.getBoundingClientRect();
      if (!box.width || !box.height) return false;
      const hit = document.elementFromPoint(box.left + box.width/2, box.top + box.height/2);
      return hit && el.contains(hit);
    });
  if (!matches.length) return 'absent';
  if (attempted || matches.length !== 1) return 'wait';
  const button = matches[0], link = button.closest('a');
  if (link) {
    const dest = new URL(link.href, page);
    if ((link.target && link.target !== '_self') || dest.origin !== location.origin || dest.searchParams.has('img_index') ||
        dest.username || dest.password || dest.pathname.replace(/\/$/, '') !== location.pathname.replace(/\/$/, ''))
      return 'wait';
  }
  button.click();
  return 'clicked';
}"""

# The post can have other videos preloaded. Require one visible, unrestricted player.
# Play muted to permit ordinary inline playback.
_PLAYER = """() => {
  if (document.querySelector('input[type=password],input[autocomplete="one-time-code"]')) return {login:true};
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
    canonical:document.querySelector('meta[property="og:url"]')?.content,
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
    if media_url(src):
        return src
    if not src.startswith('blob:'):
        return ''
    candidates = {url for url in player['sources'] if media_url(url)}
    # On a fresh post page, accept only an exact canonical page match. A share
    # redirect or stale social preview must never identify another clip.
    if not candidates and requested and meta_post(player.get('canonical')) == requested:
        candidates = {url for url in player.get('files', []) if media_url(url)}
    if not candidates:
        video_id = _identity(post)
        anchor = meta_post(player.get('link'))
        if not video_id and anchor and anchor[0] == 'facebook':
            video_id = _identity(anchor[1])
        candidates = {url for url in observed if _matches_file(url, video_id, player['duration'])}
    return candidates.pop() if len(candidates) == 1 else ''


def _play(page, provider, post, *, with_duration=False):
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
    page.goto(post, wait_until='domcontentloaded', timeout=18000)
    deadline = time.monotonic() + 12
    pinned = None
    attempted = False
    while time.monotonic() < deadline:
        current = page.url
        if _AUTH.match(urlsplit(current).path):
            raise RuntimeError('login')
        if not _allowed(current, provider, document=True) or not _same_post(pinned or post, current):
            raise RuntimeError('unavailable')
        if '/share/' not in urlsplit(current).path and urlsplit(current).hostname != 'fb.watch':
            pinned = current
        if provider == 'instagram' and pinned:
            action = page.evaluate(_CONTINUE_ON_WEB, {'page': current, 'attempted': attempted})
            if action == 'login':
                raise RuntimeError('login')
            if action == 'blocked':
                raise RuntimeError('unavailable')
            if action in ('clicked', 'wait'):
                if action == 'clicked':
                    attempted = True
                    observed.clear()
                page.wait_for_timeout(350)
                continue
        player = page.evaluate(_PLAYER)
        result = _pick(player, current, observed)
        if result and page.url == current:
            return (result, player['duration']) if with_duration else result
        page.wait_for_timeout(350)
    raise RuntimeError('unavailable')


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


def public_instagram(playwright, post):
    """One anonymous, sandboxed mobile tab. Never open a user profile here."""
    from vortex_egress import Handler, Server
    if meta_post(post) != ('instagram', post) or urlsplit(post).path.startswith('/share/'):
        raise RuntimeError('unavailable')

    class InstagramHandler(Handler):
        connect_upstream = staticmethod(_instagram_upstream)

    channel = 'msedge' if os.name == 'nt' else 'chrome' if sys.platform == 'darwin' else None
    with Server(('127.0.0.1', 0), InstagramHandler) as relay:
        thread = threading.Thread(target=relay.serve_forever, daemon=True)
        thread.start()
        try:
            engine = playwright.chromium.launch(
                channel=channel, headless=True, chromium_sandbox=True, timeout=8000,
                proxy={'server': f'http://127.0.0.1:{relay.server_address[1]}', 'bypass': '<-loopback>'},
                args=['--disable-quic', '--host-resolver-rules=MAP * ~NOTFOUND',
                      '--force-webrtc-ip-handling-policy=disable_non_proxied_udp'])
            try:
                context = engine.new_context(**playwright.devices['Pixel 5'], locale='en-US',
                                             accept_downloads=False, service_workers='block')
                page = context.new_page()
                _guard(context, page, 'instagram')
                return _play(page, 'instagram', post, with_duration=True)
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
