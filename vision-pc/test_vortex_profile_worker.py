"""Offline profile worker tests. Only the transfer is mocked for the MP4 test."""
import base64
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import vortex_worker as worker
from vortex_adapters import ADAPTERS

POST = 'https://www.facebook.com/share/v/abc123/'
CDN = 'https://video.xx.fbcdn.net/v/test.mp4?oh=private%2Fexample&oe=FFFFFFFF&tag=sd'


class ProfileWorkerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.request = dict(profileMedia=True, input=POST, directory=str(self.root), kind='download',
                            quality='balanced', maxBytes=1_000_000, ffmpeg=shutil.which('ffmpeg'))
        self.events = self.enterContext(patch.object(worker, 'EVENT_STREAM', io.StringIO()))
        self.session = self.enterContext(patch('requests.Session')).return_value.__enter__.return_value
        self.response = self.session.get.return_value.__enter__.return_value

    def invoke(self, line=CDN + '\n'):
        spec = self.root / 'request.json'
        spec.write_text(json.dumps(self.request), encoding='utf-8')
        with patch.object(sys, 'argv', ['worker', '--request', str(spec)]), \
                patch.object(sys, 'stdin', io.StringIO(line)), patch('vortex_network.install_network_guard'), \
                patch('logging.disable'), patch('vortex_race.race') as race:
            status = worker.main()
        race.assert_not_called()
        self.assertNotIn('private', self.events.getvalue())
        self.assertNotIn('fbcdn', self.events.getvalue())
        return status

    def test_reject_bad_input_before_network(self):
        for bad in [CDN, CDN + 'a' * 8193 + '\n', CDN + '&bytestart=0\n', 'http://127.0.0.1/a.mp4\n']:
            self.assertEqual(self.invoke(bad), 1)
        self.request['input'] = 'https://www.facebook.com/login/'
        self.assertEqual(self.invoke(), 1)
        self.session.get.assert_not_called()

    def test_anonymous_browser_preserves_signed_url_and_existing_transfer_validation(self):
        adapter = next(a for a in ADAPTERS if a.name == 'instagram-web')
        post = 'https://www.instagram.com/reel/Example12/'
        request = dict(self.request, input=post, profileMedia=False)
        self.response.status_code = 206
        self.response.headers = {'Content-Length': '20', 'Content-Type': 'video/mp4', 'Content-Range': 'bytes 0-19/100'}
        with patch('vortex_browser.public_instagram', return_value=(CDN, 10)) as resolve:
            with self.assertRaises(worker.WorkerError):
                adapter.run(request)
            self.session.get.assert_called_once_with(CDN, allow_redirects=False, stream=True,
                                                     timeout=(10, 25), headers={'Accept-Encoding': 'identity'})
            self.response.iter_content.assert_not_called()
            resolve.side_effect = RuntimeError('login')
            with self.assertRaises(worker.SourceError) as failure:
                adapter.run(request)
            self.assertEqual(failure.exception.category, 'authentication')
        self.assertNotIn(CDN, self.events.getvalue())

    def test_header_rejections_and_upstream_errors_stay_private(self):
        for status, headers in [
            (206, {'Content-Range': 'bytes 10-29/30'}), (206, {}), (200, {'Content-Range': 'bytes 0-19/80'}),
            (302, {'Location': 'https://example.org/'}), (200, {'Content-Type': 'text/html'}),
            (200, {'Content-Length': '3000000'}), (200, {'Content-Encoding': 'gzip'})
        ]:
            self.response.status_code = status
            self.response.headers = {'Content-Length': '20', 'Content-Type': 'video/mp4', **headers}
            self.assertEqual(self.invoke(), 1)
        self.response.iter_content.assert_not_called()
        self.response.headers = {'Content-Type': 'video/mp4', 'Content-Length': '20'}
        self.response.iter_content.return_value = [b'bad bytes'.ljust(20)]
        self.assertEqual(self.invoke(), 1)
        self.session.get.side_effect = RuntimeError('failure fetching ' + CDN)
        self.assertEqual(self.invoke(), 1)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_progressive_instagram_requires_two_full_tracks_before_export(self):
        def signed(seconds):
            metadata = dict(vencode_tag='xpv_progressive.INSTAGRAM.CLIPS.C3.720.dash_baseline_1_v1',
                            duration_s=seconds, xpv_asset_id=42)
            return ('https://scontent.cdninstagram.com/clip.mp4?oh=signed%2Fexample&efg=' +
                    base64.urlsafe_b64encode(json.dumps(metadata).encode()).decode())
        request = dict(self.request, input='https://www.instagram.com/reel/Example12/', profileMedia=False)
        with self.assertRaises(worker.WorkerError):
            worker.browser_artifact(self.request, signed(1))
        with self.assertRaises(worker.WorkerError):
            worker.browser_artifact(request, signed(1), 12)
        self.session.get.assert_not_called()
        self.response.status_code = 200
        for audio, expected, ok in [(0, 1, False), (0.25, 1, False), (1, 12, False), (1, 1, True)]:
            with self.subTest(audio=audio, expected=expected), tempfile.TemporaryDirectory() as directory:
                request['directory'] = directory
                fixture = Path(directory) / 'fixture.mp4'
                command = [request['ffmpeg'], '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=12']
                if audio:
                    command.extend(['-f', 'lavfi', '-t', str(audio), '-i', 'anullsrc=r=44100:cl=stereo'])
                subprocess.run(command + ['-t', '1', '-c:v', 'libx264', '-c:a', 'aac', str(fixture)],
                               check=True, timeout=60)
                data = fixture.read_bytes()
                self.response.headers = {'Content-Length': str(len(data)), 'Content-Type': 'video/mp4'}
                self.response.iter_content.return_value = [data]
                if not ok:
                    with patch.object(worker, 'export_media') as export, self.assertRaises(worker.WorkerError):
                        worker.browser_artifact(request, signed(expected))
                    export.assert_not_called()
                else:
                    result = worker.verify_result(worker.browser_artifact(request, signed(expected)), request)
                    self.assertEqual(result['media']['url'], request['input'])
                    self.assertEqual(result['media']['acodec'], 'aac')
                    self.assertEqual(result['media']['vcodec'], 'h264')
                    self.assertNotIn('cdninstagram.com', json.dumps(result))
                self.assertEqual(self.session.get.call_args.args[0], signed(expected))
        self.assertNotIn('cdninstagram.com', self.events.getvalue())

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_full_range_inspect_then_download_retains_only_post(self):
        fixture = self.root / 'fixture.mp4'
        subprocess.run([self.request['ffmpeg'], '-v', 'error', '-f', 'lavfi', '-i',
                        'testsrc2=size=96x64:rate=12', '-f', 'lavfi', '-i', 'sine=frequency=440',
                        '-t', '0.5', '-c:v', 'libx264', '-c:a', 'aac', str(fixture)],
                       check=True, timeout=60)
        data = fixture.read_bytes()
        self.response.iter_content.return_value = [data[:30], data[30:]]
        for kind, status in [('inspect', 206), ('download', 200)]:
            self.response.status_code = status
            self.response.headers = {'Content-Length': str(len(data)), 'Content-Type': 'video/mp4'}
            if status == 206:
                self.response.headers['Content-Range'] = f'bytes 0-{len(data)-1}/{len(data)}'
            self.request['kind'] = kind
            self.assertEqual(self.invoke(), 0)
            self.assertFalse(self.session.trust_env)
            self.session.get.assert_called_with(CDN, allow_redirects=False, stream=True, timeout=(10, 25),
                                                headers={'Accept-Encoding': 'identity'})
            event = json.loads(self.events.getvalue().splitlines()[-1])
            self.assertTrue(event['complete'])
            self.assertEqual(event['media']['url'], POST)
            self.assertEqual(event['media']['vcodec'], 'h264')
            self.assertEqual(event['media']['acodec'], 'aac')
            if kind == 'inspect':
                self.assertNotIn('filename', event)
                self.assertFalse((self.root / 'export.mp4').exists())
            else:
                self.assertTrue((self.root / event['filename']).is_file())


if __name__ == '__main__':
    unittest.main()
