"""Offline checks only. The optional browser fixture never opens a real post."""
import base64
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import vortex_browser as browser

POST = 'https://www.facebook.com/watch/?v=205'
FILE = 'https://video.example.fbcdn.net/video.mp4?oh=opaque%2Fexample%3D&oe=FFFFFFFF'
REEL = 'https://www.instagram.com/reel/AbC-12/'
VIDEO = 'https://scontent.cdninstagram.com/v/clip.mp4?oh=test%2Fonly&oe=FFFFFFFF'


def fixture(video_id=205, duration=19, encoding='xpv_progressive.FACEBOOK.sd'):
    info = {'vencode_tag': encoding, 'xpv_asset_id': video_id, 'duration_s': duration}
    return FILE + '&efg=' + base64.urlsafe_b64encode(json.dumps(info).encode()).decode()


class ProfileBrowserTests(unittest.TestCase):
    def test_instagram_navigation_and_public_browser_egress(self):
        self.assertTrue(browser._same_post(REEL, 'https://m.instagram.com/owner/p/AbC-12'))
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
                self.assertNotEqual(page.evaluate(browser._CONTINUE_ON_WEB,
                                                  {'page': page.url, 'attempted': False}), 'clicked', markup)
            return result

        with sync_playwright() as pw, patch.object(browser, '_play', playback), \
                patch('vortex_egress.connect_public', side_effect=ValueError('offline')):
            self.assertEqual(browser.public_instagram(pw, REEL), (VIDEO, 10.25))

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
            engine = pw.chromium.launch(executable_path=None if path == 'installed' else path)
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
