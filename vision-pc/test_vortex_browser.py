"""Offline checks only. The optional browser fixture never opens a real post."""
import base64
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import vortex_browser as browser

POST = 'https://www.facebook.com/watch/?v=205'
FILE = 'https://video.example.fbcdn.net/video.mp4?oh=opaque%2Fexample%3D&oe=FFFFFFFF'
REEL = 'https://www.instagram.com/reel/AbC-12/'
VIDEO = 'https://scontent.cdninstagram.com/v/clip.mp4?oh=test%2Fonly&oe=FFFFFFFF'
SHARE = 'https://www.instagram.com/share/reel/ShareToken/'
MIXED = 'xpv_progressive.INSTAGRAM.CLIPS.C3.720.dash_baseline_1_v1'


def fixture(video_id=205, duration=19, encoding='xpv_progressive.FACEBOOK.sd'):
    info = {'vencode_tag': encoding, 'xpv_asset_id': video_id, 'duration_s': duration}
    return FILE + '&efg=' + base64.urlsafe_b64encode(json.dumps(info).encode()).decode()


class ProfileBrowserTests(unittest.TestCase):
    def test_windows_channel_fallback_preserves_sandbox_and_proxy(self):
        pw = Mock()
        pw.chromium.launch.side_effect = [FileNotFoundError('private'), 'engine']
        with patch.object(browser.os, 'name', 'nt'):
            self.assertEqual(browser._launch_public(pw, 3456), ('engine', 'msedge'))
        calls = pw.chromium.launch.call_args_list
        self.assertEqual([c.kwargs['channel'] for c in calls], ['chrome', 'msedge'])
        for c in calls:
            self.assertTrue(c.kwargs['chromium_sandbox'])
            self.assertTrue(c.kwargs['headless'])
            self.assertEqual(c.kwargs['proxy'], {'server': 'http://127.0.0.1:3456', 'bypass': '<-loopback>'})
            self.assertIn('--disable-quic', c.kwargs['args'])
            self.assertIn('--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', c.kwargs['args'])
            self.assertIn('--force-webrtc-ip-handling-policy=disable_non_proxied_udp', c.kwargs['args'])

    def test_launch_errors_are_fixed_codes(self):
        for error, code in [(FileNotFoundError(FILE), 'instagram_executable'),
                            (PermissionError(FILE), 'instagram_permission'),
                            (TimeoutError(FILE), 'instagram_launch_timeout'),
                            (Exception(FILE + ' exitCode=1002'), 'instagram_edge_exit'),
                            (Exception(FILE), 'instagram_browser')]:
            pw = Mock()
            pw.chromium.launch.side_effect = [FileNotFoundError(FILE), error]
            with patch.object(browser.os, 'name', 'nt'), self.assertRaises(browser.BrowserFailure) as caught:
                browser._launch_public(pw, 3456)
            self.assertEqual(str(caught.exception), code)
            self.assertIsNone(caught.exception.__context__)

    @unittest.skipUnless(os.environ.get('VORTEX_TEST_CHROMIUM'), 'set VORTEX_TEST_CHROMIUM to run Playwright')
    def test_startup_renders_and_checks_connect_without_external_network(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw, patch('vortex_egress.connect_public') as connect:
            self.assertIn(browser.public_instagram(pw, REEL, check_only=True), ('chrome', 'msedge', 'chromium'))
            connect.assert_not_called()

    def test_mixed_progressive_encoding_requires_direct_instagram_player(self):
        def url(**details):
            return fixture(encoding=MIXED, **details).replace(FILE, VIDEO)
        mixed = url()
        self.assertEqual(browser.media_details(mixed), (mixed, 19))
        self.assertEqual(browser._pick({'src': mixed, 'canonical': REEL}, REEL, set()), mixed)
        for post in [POST, SHARE]:
            self.assertEqual(browser._pick({'src': mixed}, post, set()), '')
        blob = dict(src='blob:local', sources=[mixed], files=[mixed], canonical=REEL, duration=19)
        self.assertEqual(browser._pick(blob, REEL, {mixed}), '')
        self.assertFalse(browser._matches_file(mixed, '205', 19))
        for bad in [fixture(encoding=MIXED), url(video_id=None), url(duration=0),
                    url(duration=True), url(duration='19'), url(duration=32*3600),
                    mixed + '&byteStart=0', mixed + '&fragment=4', mixed + '&efg=bad',
                    mixed.replace('/clip.mp4', '/dash/clip.mp4'),
                    mixed.replace('cdninstagram.com', 'fbcdn.net')]:
            self.assertEqual(browser.media_details(bad), ('', None))
        for tag in ['dash', 'xpv_dash.INSTAGRAM.CLIPS.C3.720.dash_baseline_1_v1',
                    MIXED + '.video_only', MIXED.replace('dash', 'hls'), MIXED + '_segment']:
            self.assertEqual(browser.media_url(fixture(encoding=tag).replace(FILE, VIDEO)), '')

    @unittest.skipUnless(os.environ.get('VORTEX_TEST_CHROMIUM'), 'set VORTEX_TEST_CHROMIUM to run Playwright')
    def test_public_browser_reaches_the_guarded_relay_without_external_dns(self):
        # page.route() fixtures alone cannot detect a browser that never
        # reaches the relay. Deny every CONNECT and check the actual handshake.
        from playwright.sync_api import Error, sync_playwright
        host = 'vortex-check.invalid'
        seen = []
        def deny(authority):
            seen.append(authority)
            raise ValueError('offline')
        def probe(page, *_args, **_kwargs):
            with self.assertRaises(Error):
                page.goto('https://' + host + '/', timeout=3000)
        with sync_playwright() as pw, patch.object(browser, '_play', probe), \
                patch.object(browser, '_instagram_upstream', deny), \
                patch.object(browser, '_allowed', side_effect=lambda url, *_a: url == 'https://' + host + '/'):
            browser.public_instagram(pw, REEL)
        self.assertIn(host + ':443', seen)

    def test_instagram_navigation_and_public_browser_egress(self):
        self.assertTrue(browser._same_post(REEL, 'https://m.instagram.com/owner/p/AbC-12'))
        self.assertEqual(browser._pick({'src': 'blob:local', 'sources': [], 'files': [VIDEO],
                                        'canonical': 'https://www.instagram.com/owner/p/AbC-12/'}, REEL, set()), VIDEO)
        for other in ('https://www.instagram.com/reel/aBc-12/', REEL + '?img_index=2',
                      'https://www.instagram.com/share/reel/AbC-12/', POST):
            self.assertFalse(browser._same_post(REEL, other))
            with self.assertRaisesRegex(RuntimeError, '^unavailable$'):
                browser._pick({'src': VIDEO, 'canonical': other}, REEL, set())
        with patch('vortex_egress.connect_public') as connect:
            for rejected in ['facebook.com:443', 'instagram.com:80', 'instagram.com.example:443',
                             '127.0.0.1:443', 'www.instagram.com@localhost:443', 'instagram.com:8765']:
                with self.assertRaises(ValueError):
                    browser._instagram_upstream(rejected)
            connect.assert_not_called()
            for accepted in ['www.instagram.com:443', 'static.cdninstagram.com:443', 'scontent.xx.fbcdn.net:443']:
                browser._instagram_upstream(accepted)
                connect.assert_called_with(accepted)

    @unittest.skipUnless(os.environ.get('VORTEX_TEST_CHROMIUM'), 'set VORTEX_TEST_CHROMIUM to run Playwright')
    def test_offline_instagram_app_prompt(self):
        from playwright.sync_api import sync_playwright
        # Use the actual anonymous context, relay and player scripts. Only the
        # page contents are fixtures. No DNS, network or real account.
        original = browser._play
        def playback(page, provider, post, **options):
            html = """
            <button onclick="window.other=true">Open Instagram</button>
            <button onclick="window.other=true">Sign up</button>
            <p>Watch this reel in the app</p>
            <script>
              window.clicks = 0;
              const show = () => {
                window.clicks++;
                setTimeout(() => {
                  document.body.innerHTML = '<video style="width:320px;height:480px"></video>';
                  const video = document.querySelector('video');
                  for (const [k,v] of Object.entries({readyState:4,videoWidth:720,videoHeight:1280,
                     duration:10.25,played:{length:1},currentSrc:'""" + VIDEO + """'}))
                    Object.defineProperty(video,k,{value:v});
                }, 450);
              };
              setTimeout(() => {
                document.body.insertAdjacentHTML('beforeend',
                  '<div role="button" onclick="show()"><span> Continue  on web </span></div>');
              }, 100);
            </script>"""
            def serve(route):
                if route.request.url == post:
                    route.fulfill(body=html, content_type='text/html')
                else:
                    route.abort()
            page.route('**/*', serve)
            self.assertTrue(page.evaluate('navigator.userAgent.includes("Mobile")'))
            result = original(page, provider, post, **options)
            self.assertEqual(page.evaluate('[window.clicks, !!window.other]'), [1, False])
            # This is the same action used in the opt-in browser. Never
            # improvise a click when a challenge or different button appears.
            for markup in ('<button>Continue</button>', '<button>Log in</button>',
                           '<button hidden>Continue on web</button>',
                           '<button disabled>Continue on web</button>',
                           '<a href="/accounts/login/">Continue on web</a>',
                           '<a href="/reel/Other/">Continue on web</a>',
                           '<a href="?img_index=2">Continue on web</a>',
                           '<div role="dialog">Log in to see this post</div><button>Continue on web</button>',
                           '<div role="dialog">Cookie consent</div><button>Continue on web</button>',
                           '<button>Continue on web</button>' * 2,
                           '<form><button>Continue on web</button></form>',
                           '<form id="outside"></form><button form="outside">Continue on web</button>',
                           '<input type="password"><button>Continue on web</button>',
                           '<input autocomplete="one-time-code"><button>Continue on web</button>'):
                page.evaluate('(markup) => { document.body.innerHTML=markup }', markup)
                self.assertIn(page.evaluate(browser._CONTINUE_ON_WEB, {'page': page.url}),
                              ('absent', 'wait', 'login', 'blocked'), markup)
            page.evaluate("""() => { document.body.innerHTML =
              '<header><span onclick="window.mobile = true">Continue on web</span></header>' +
              '<p>Watch this reel in the app</p><button>Open Instagram</button>' }""")
            self.assertEqual(page.evaluate(browser._CONTINUE_ON_WEB, {'page': page.url}), 'continue')
            self.assertTrue(page.evaluate('window.mobile'))
            return result

        with sync_playwright() as pw, patch.object(browser, '_play', playback), \
                patch('vortex_egress.connect_public', side_effect=ValueError('offline')):
            self.assertEqual(browser.public_instagram(pw, REEL), (VIDEO, 10.25))

    @unittest.skipUnless(os.environ.get('VORTEX_TEST_CHROMIUM'), 'set VORTEX_TEST_CHROMIUM to run Playwright')
    def test_public_mobile_continue_navigation_catches_brief_paused_video(self):
        from playwright.sync_api import sync_playwright
        original = browser._play
        def playback(page, provider, post, **options):
            first = """<header><a role="link" href="?l=sample"><span>Continue on web</span></a></header>
                       <p>Watch this reel in the app</p><button>Open Instagram</button><button>Sign up</button>"""
            second = """<video style="width:320px;height:420px"></video>
                <script>
                const video = document.querySelector('video');
                Object.defineProperty(video, 'currentSrc', {value: '""" + VIDEO + """'});
                video.dispatchEvent(new Event('loadstart'));
                setTimeout(() => video.remove(), 100);
                </script>"""
            def serve(route):
                if route.request.url in (REEL, REEL + '?l=sample'):
                    route.fulfill(content_type='text/html', body=first if route.request.url == REEL else second)
                else:
                    route.abort()
            page.route('**/*', serve)
            self.assertTrue(page.evaluate('navigator.userAgent.includes("iPhone")'))
            result = original(page, provider, post, **options)
            self.assertEqual(page.url, REEL + '?l=sample')
            return result
        with sync_playwright() as pw, patch.object(browser, '_play', playback), \
                patch('vortex_egress.connect_public', side_effect=ValueError('offline')):
            self.assertEqual(browser.public_instagram(pw, REEL), (VIDEO, None))

    @unittest.skipUnless(os.environ.get('VORTEX_TEST_CHROMIUM'), 'set VORTEX_TEST_CHROMIUM to run Playwright')
    def test_offline_desktop_signup_overlay_after_mobile_has_no_player(self):
        from playwright.sync_api import sync_playwright
        original = browser._play
        layouts = []
        close = """<div role="button" tabindex="0" onclick="dismiss()"><div>
          <svg aria-label="Close" role="img" width="18" height="18">
            <title>Close</title><polyline points="0,0 18,18"></polyline>
            <line x1="18" y1="0" x2="0" y2="18"></line>
          </svg></div></div>"""
        prompt = """<div>Never miss a post from <b>example</b></div>
                    <div>Sign up for Instagram to stay in the loop.</div>
                    <button onclick="wrong()">Sign up</button><button onclick="wrong()">Log in</button>"""
        html = """
          <link rel="canonical" href="https://www.instagram.com/creator/reel/AbC-12/">
          <input type="password" style="display:none">
          <script>
          window.bad = 0; window.dismissed = 0;
          function wrong(){window.bad++}
          function dismiss(){
            window.dismissed++;
            setTimeout(() => {
              document.body.innerHTML='<video style="width:300px;height:420px"></video>';
              const video=document.querySelector('video');
              for (const [k,v] of Object.entries({readyState:4,videoWidth:720,videoHeight:1280,
                   duration:10.25,played:{length:1},currentSrc:'""" + VIDEO + """'}))
                Object.defineProperty(video,k,{value:v});
            }, 400);
          }
          setTimeout(() => document.body.innerHTML = """ + json.dumps(
              '<section role="dialog">' + prompt + close + '</section>') + """, 700);
          </script><body></body>"""

        def playback(page, provider, post, **options):
            layouts.append(page.evaluate('navigator.userAgent.includes("Mobile")'))
            if layouts[-1]:
                raise RuntimeError('no_player')
            def serve(route):
                if route.request.url == SHARE:
                    return route.fulfill(content_type='text/html',
                                         body='<script>location.replace("/reel/AbC-12/")</script>')
                if route.request.url == REEL:
                    return route.fulfill(body=html, content_type='text/html')
                route.abort()
            page.route('**/*', serve)
            result = original(page, provider, post, **options)
            self.assertEqual(page.evaluate('[window.dismissed,window.bad]'), [1, 0])
            for markup in (close, '<article>' + prompt + '</article>' + close,
                           '<div>' + prompt + close + close + '</div>',
                           '<div>' + prompt + close.replace('aria-label="Close"', 'aria-label="Sign up"') + '</div>',
                           '<div>' + prompt + '<input type="password">' + close + '</div>',
                           '<div>' + prompt + '<form>' + close + '</form></div>',
                           '<div>' + prompt + close.replace('tabindex="0"', 'hidden') + '</div>',
                           '<div>' + prompt + close.replace('tabindex="0"', 'aria-disabled="true"') + '</div>'):
                page.evaluate('(html) => {document.body.innerHTML=html}', markup)
                self.assertIn(page.evaluate(browser._CONTINUE_ON_WEB, {'page': page.url}),
                              ('absent', 'wait', 'login', 'blocked'), markup)
            page.evaluate('(html) => {document.body.innerHTML=html}', '<div>' + prompt + close + '</div>')
            self.assertEqual(page.evaluate(browser._CONTINUE_ON_WEB, {'page': page.url}), 'close')
            self.assertEqual(page.evaluate(browser._CONTINUE_ON_WEB, {'page': page.url, 'attempted':['close']}), 'wait')
            self.assertEqual(page.evaluate('[window.dismissed,window.bad]'), [2, 0])
            return result

        with sync_playwright() as pw, patch.object(browser, '_play', playback), \
                patch('vortex_egress.connect_public', side_effect=ValueError('offline')):
            self.assertEqual(browser.public_instagram(pw, SHARE), (VIDEO, 10.25))
            self.assertEqual(layouts, [True, False])

    def test_network_and_navigation_rules(self):
        self.assertTrue(browser._allowed(FILE, 'facebook'))
        self.assertFalse(browser._allowed(FILE, 'facebook', True))
        for url in ['http://www.facebook.com/', 'https://evilfacebook.com/', 'https://www.facebook.com.example/',
                    'https://localhost/', 'https://user@facebook.com/', 'https://facebook.com:8443/']:
            self.assertFalse(browser._allowed(url, 'facebook'))
        self.assertTrue(browser._same_post('https://www.facebook.com/share/v/abc/', POST))
        self.assertTrue(browser._same_post(POST, 'https://www.facebook.com/user/videos/205/'))
        for url in ['https://www.facebook.com/', 'https://www.instagram.com/reel/205/',
                    'https://www.facebook.com/watch/?v=999', 'https://www.facebook.com/login/']:
            self.assertFalse(browser._same_post(POST, url))

    def test_profile_never_opens_for_wrong_provider_or_control_route(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(RuntimeError, '^unavailable$'):
                browser.login(Path(directory), 'facebook')
            with self.assertRaises(RuntimeError):
                browser.resolve(Path(directory), 'facebook', POST)
            (Path(directory) / 'vortex-provider').write_text('instagram', encoding='ascii')
            with self.assertRaises(RuntimeError):
                browser.resolve(Path(directory), 'facebook', POST)
            for url in ['https://www.instagram.com/reel/abc/', 'https://www.facebook.com/login/', POST + '&next=bad']:
                with self.assertRaisesRegex(RuntimeError, '^unavailable$'):
                    browser.resolve(Path(directory), 'facebook', url)
        with patch.object(browser, '_run', side_effect=Exception('Failure at ' + FILE)):
            with self.assertRaisesRegex(RuntimeError, '^unavailable$') as caught:
                browser.resolve(Path('unused'), 'facebook', POST)
            self.assertIsNone(caught.exception.__context__)

    def test_exact_media_only(self):
        self.assertEqual(browser._pick({'src': FILE}, POST, set()), FILE)
        for state in ('blocked', 'login'):
            with self.assertRaises(RuntimeError):
                browser._pick({state: True}, POST, {FILE})
        blob = {'src': 'blob:https://www.facebook.com/example', 'duration': 19.019, 'sources': []}
        unrelated = {FILE, fixture(90), fixture(duration=60), fixture(encoding='dash'), fixture()+'&bytestart=0'}
        self.assertEqual(browser._pick(blob, POST, unrelated), '')
        self.assertEqual(browser._pick(blob, POST, unrelated | {fixture()}), fixture())
        self.assertEqual(browser._pick(blob, POST, {fixture(), fixture()+'&other=2'}), '')
        self.assertEqual(browser._pick(blob, 'https://www.facebook.com/user/posts/205', {fixture()}), '')
        self.assertEqual(browser._pick(dict(blob, sources=[FILE]), POST, unrelated), FILE)
        self.assertEqual(browser._pick(dict(blob, sources=[FILE, fixture()]), POST, unrelated), '')
        post = 'https://www.facebook.com/user/posts/555/'
        self.assertEqual(browser._pick(dict(blob, link=POST), post, {fixture()}), fixture())
        self.assertEqual(browser._pick(dict(blob, canonical=POST, files=[FILE]), post, unrelated), '')
        self.assertEqual(browser._pick(dict(blob, canonical=post, files=[FILE]), post, unrelated), FILE)

    @unittest.skipUnless(os.environ.get('VORTEX_TEST_CHROMIUM'), 'set VORTEX_TEST_CHROMIUM=installed to run Playwright')
    def test_offline_chromium_player_and_network(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            path = os.environ['VORTEX_TEST_CHROMIUM']
            engine = pw.chromium.launch(executable_path=None if path == 'installed' else path, chromium_sandbox=True)
            page = engine.new_page()
            browser._guard(page.context, page, 'facebook')
            requests = []
            scenario = ''
            def serve(route):
                url = route.request.url
                requests.append(url)
                if url == POST:
                    page_html = """<video style="width:300px;height:200px"></video>
                    <script>
                    const video=document.querySelector('video');
                    for(const [k,v] of Object.entries({readyState:4, videoWidth:176,videoHeight:132,
                        duration:19.019, played:{length:1},currentSrc:'blob:https://www.facebook.com/example'}))
                        Object.defineProperty(video,k,{value:v});
                    """ + scenario + """</script>"""
                    route.fulfill(body=page_html, content_type='text/html')
                elif url in (fixture(), fixture(90)):
                    route.fulfill(body=b'fixture', content_type='video/mp4',
                                  headers={'Access-Control-Allow-Origin':'*'})
                else:
                    route.abort()
            page.route('**/*', serve)
            scenario = f"fetch('{fixture(90)}');fetch('{fixture()}');"
            self.assertEqual(browser._play(page, 'facebook', POST), fixture())
            scenario = """video.setAttribute('controlslist','nodownload');"""
            with self.assertRaisesRegex(RuntimeError, '^unavailable$'):
                browser._play(page, 'facebook', POST)
            scenario = """document.body.insertAdjacentHTML('beforeend','<input type=password>');"""
            with self.assertRaisesRegex(RuntimeError, '^login$'):
                browser._play(page, 'facebook', POST)
            self.assertEqual(set(requests), {POST, fixture(90), fixture()})
            engine.close()


if __name__ == '__main__':
    unittest.main()
