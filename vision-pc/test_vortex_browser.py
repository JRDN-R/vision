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


def fixture(video_id=205, duration=19, encoding='xpv_progressive.FACEBOOK.sd'):
    info = {'vencode_tag': encoding, 'xpv_asset_id': video_id, 'duration_s': duration}
    return FILE + '&efg=' + base64.urlsafe_b64encode(json.dumps(info).encode()).decode()


class ProfileBrowserTests(unittest.TestCase):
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
