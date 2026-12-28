"""Offline adapter/format tests with real yt-dlp selection and local fixtures."""
import builtins
import copy
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import yt_dlp

import vortex_worker as worker


class VortexAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.events = io.StringIO()
        self.output = patch.object(worker, 'EVENT_STREAM', self.events)
        self.output.start()
        self.url = patch.object(worker, 'safe_url', side_effect=lambda value: value if isinstance(value, str) and value.startswith('https://') else None)
        self.url.start()

    def tearDown(self):
        self.output.stop()
        self.url.stop()
        self.temp.cleanup()

    def request(self, **changes):
        value = {'input': 'https://media.example.com/video', 'kind': 'download',
                 'quality': 'balanced', 'directory': str(self.root), 'maxBytes': 100000,
                 'maxDuration': 7200, 'ffmpeg': str(self.root / 'ffmpeg')}
        value.update(changes)
        return value

    def choose(self, formats, quality, audio=False):
        # Use yt-dlp's real ranking and fallback implementation, not a string
        # comparison that could pass even when a preset selects the wrong type.
        options = {'quiet': True, 'no_warnings': True,
                   'format': worker.format_selector(quality, audio)}
        if not audio:
            options['format_sort'] = list(worker.MP4_FORMAT_SORT)
        with yt_dlp.YoutubeDL(options) as ydl:
            return ydl.process_ie_result({'id': 'fixture', 'title': 'Fixture media',
                'webpage_url': 'https://media.example.com/', 'formats': copy.deepcopy(formats)}, download=False)

    @staticmethod
    def video(height):
        return {'format_id': str(height), 'url': 'https://media.example.com/' + str(height),
                'width': height * 16 // 9, 'height': height, 'fps': 30, 'ext': 'mp4',
                'vcodec': 'avc1', 'acodec': 'aac', 'tbr': height}

    @staticmethod
    def audio(bitrate):
        return {'format_id': 'audio' + str(bitrate), 'url': 'https://media.example.com/audio' + str(bitrate),
                'ext': 'm4a', 'vcodec': 'none', 'acodec': 'aac', 'abr': bitrate, 'tbr': bitrate}

    def test_h264_copy_preference_keeps_resolution_and_frame_rate(self):
        avc = dict(self.video(1080), format_id='avc-1080', vcodec='avc1.640028')
        vp9 = dict(self.video(1080), format_id='vp9-1080',
                   ext='webm', vcodec='vp09.00.40.08')
        self.assertEqual(self.choose([vp9, avc], 'balanced')['format_id'], 'avc-1080')
        # A 60 fps VP9 source must beat a 30 fps AVC source; no downgrade.
        self.assertEqual(self.choose([vp9 | {'fps': 60}, avc], 'balanced')['format_id'], 'vp9-1080')
        self.assertEqual(self.choose([vp9, avc, self.video(2160)], 'max')['height'], 2160)

    def test_encoding_threads_are_bounded_and_reserve_vision_headroom(self):
        with patch.object(worker.os, 'cpu_count', return_value=32):
            self.assertEqual(worker.encode_cpu_threads(), 8)
            self.assertEqual(worker.encode_cpu_threads(processing=True), 2)
        with patch.object(worker.os, 'cpu_count', return_value=8):
            self.assertEqual(worker.encode_cpu_threads(), 2)
        with patch.object(worker.os, 'cpu_count', return_value=256):
            self.assertEqual(worker.encode_cpu_threads(), 8)

    def test_real_quality_selection_caps_video_and_max_preserves_best(self):
        formats = [self.video(height) for height in (360, 480, 720, 1080, 2160)]
        for quality, height in [('small', 480), ('balanced', 1080), ('max', 2160)]:
            with self.subTest(quality=quality):
                self.assertEqual(self.choose(formats, quality)['height'], height)

    def test_no_low_resolution_video_never_silently_downloads_audio_only(self):
        formats = [self.audio(128), self.audio(256), self.video(2160)]
        for quality in ('small', 'balanced', 'max'):
            with self.subTest(quality=quality):
                result = self.choose(formats, quality)
                self.assertEqual(result['height'], 2160)
                self.assertNotEqual(result['vcodec'], 'none')

    def test_audio_sources_keep_highest_original_audio_for_every_preset(self):
        formats = [self.audio(bitrate) for bitrate in (64, 128, 256)]
        for quality in ('small', 'balanced', 'max'):
            for explicit_audio in (False, True):
                with self.subTest(quality=quality, explicit_audio=explicit_audio):
                    self.assertEqual(self.choose(formats, quality, explicit_audio)['abr'], 256)

    def test_metadata_uses_selected_streams_and_probe_without_inventing_values(self):
        info = {'title': 'Live\nfixture', 'extractor_key': 'Example',
                'webpage_url': 'https://media.example.com/video',
                'requested_formats': [dict(self.video(2160), fps=60, acodec='none'), dict(self.audio(256), asr=48000, audio_channels=2)]}
        media = worker.media_from_info(info)
        self.assertEqual((media['height'], media['fps'], media['abr'], media['asr'], media['audioChannels']),
                         (2160, 60, 256, 48000, 2))
        self.assertEqual(media['title'], 'Live fixture')
        empty = worker.media_from_info({'_type': 'url', 'title': 'Search result'})
        self.assertEqual(empty['mediaType'], 'unknown')
        self.assertIsNone(empty['height'])
        self.assertIsNone(empty['fps'])
        probe = {'streams': [{'codec_type': 'video', 'width': 1920, 'height': 1080,
                              'codec_name': 'h264', 'avg_frame_rate': '30000/1001'},
                             {'codec_type': 'audio', 'codec_name': 'aac', 'sample_rate': '44100',
                              'bit_rate': '192000', 'channels': 2}], 'format': {'duration': '61.25'}}
        observed = worker.apply_probe(media, probe)
        self.assertEqual((observed['width'], observed['height'], observed['abr'], observed['asr']),
                         (1920, 1080, 192, 44100))
        self.assertAlmostEqual(observed['fps'], 29.97002997)
        self.assertEqual(observed['duration'], 61.25)
        self.assertIsNone(worker.number(float('inf')))
        self.assertIsNone(worker.number(float('nan')))

    def test_local_probe_cannot_open_external_or_playlist_inputs(self):
        local = self.root / 'media.mp4'
        local.write_bytes(b'fixture')
        probe = self.root / ('ffprobe.exe' if os.name == 'nt' else 'ffprobe')
        probe.touch()
        with patch.object(worker.subprocess, 'run', return_value=SimpleNamespace(stdout=b'{"streams": []}')) as execute:
            self.assertEqual(worker.probe_file(local, str(self.root / 'ffmpeg'), self.root), {'streams': []})
            args = execute.call_args.args[0]
            self.assertEqual(args[args.index('-protocol_whitelist') + 1], 'file,pipe')
            allowed = args[args.index('-format_whitelist') + 1].split(',')
            for blocked in ('hls', 'dash', 'concat', 'image2', 'sdp'):
                self.assertNotIn(blocked, allowed)
            with self.assertRaises(worker.WorkerError):
                worker.probe_file(self.root.parent / 'outside.mp4', str(self.root / 'ffmpeg'), self.root)
            self.assertEqual(execute.call_count, 1)

    def test_specialist_dependencies_fail_with_actionable_messages(self):
        original = builtins.__import__
        def absent(name, *args, **kwargs):
            if name.split('.')[0] in ('spotdl', 'gallery_dl'):
                raise ImportError('simulated missing dependency')
            return original(name, *args, **kwargs)
        with patch('builtins.__import__', side_effect=absent):
            with self.assertRaisesRegex(worker.WorkerError, 'not installed'):
                worker.collect_gallery('https://instagram.com/p/example', 50)
            with self.assertRaisesRegex(worker.WorkerError, 'not installed'):
                worker.run_spotify(self.request(input='https://open.spotify.com/track/' + 'a' * 22))

    def test_actual_download_event_contract_and_unknown_progress(self):
        media = dict(self.video(1080), id='fixture', title='Real metadata',
                     webpage_url='https://media.example.com/video', duration=30)
        captured = {}
        root = self.root
        class FakeYoutubeDL:
            def __init__(self, options):
                captured.update(options)
            def build_format_selector(self, specification):
                return lambda context: iter(context['formats'][-1:])
            def __enter__(self): return self
            def __exit__(self, *_unused): return False
            def extract_info(self, value, download=False):
                return copy.deepcopy(media)
            def process_ie_result(self, info, download=True):
                hook = captured['progress_hooks'][0]
                hook({'status': 'downloading', 'downloaded_bytes': 4, 'total_bytes_estimate': 10})
                hook({'status': 'finished', 'downloaded_bytes': 10, 'total_bytes': 10})
                (root / 'media.mp4').write_bytes(b'0123456789')
                return info
        with patch.object(worker, 'configure_ytdlp_safety'), patch.object(yt_dlp, 'YoutubeDL', FakeYoutubeDL), \
                patch.object(worker, 'probe_file', return_value={}), \
                patch.object(worker, 'export_media', side_effect=lambda artifact, *_args: artifact):
            result = worker.run_ytdlp(self.request())
        self.assertTrue(result['complete'])
        self.assertEqual(result['filename'], 'media.mp4')
        self.assertEqual(result['results'], [result['media']])
        self.assertEqual(result['media']['title'], 'Real metadata')
        self.assertEqual(result['media']['height'], 1080)
        emitted = [json.loads(line) for line in self.events.getvalue().splitlines()]
        downloading = next(item for item in emitted if item['phase'] == 'Downloading media')
        self.assertIsNone(downloading['progress'], 'Estimated bytes must not become an invented percentage')
        self.assertEqual(captured['proxy'], '')
        self.assertIsNone(captured['cookiefile'])
        self.assertFalse(captured['usenetrc'])
        self.assertFalse(captured['allow_unplayable_formats'])

    def test_real_search_processing_keeps_long_live_results_and_adds_music(self):
        targets = []
        # Keep yt-dlp's real flat-playlist processing and match-filter calls.
        # Only replace the remote extractor response.
        def extract(ydl, value, download=False, **unused):
            targets.append(value)
            music = value.startswith('https://music.youtube.com/search?')
            entries = [dict(_type='url', ie_key='Youtube', id='abcdefghij1' if music else 'abcdefghij2',
                            url='https://www.youtube.com/watch?v=abcdefghij1' if music else 'https://www.youtube.com/watch?v=abcdefghij2',
                            title='Music match' if music else 'Eight hour result', duration=180 if music else 28800),
                       dict(_type='url', ie_key='Youtube', id='abcdefghij3',
                            url='https://www.youtube.com/watch?v=abcdefghij3', title='Live result', is_live=True)]
            return ydl.process_ie_result(dict(_type='playlist', id='search', title='Search', entries=entries,
                                              extractor='youtube:search', extractor_key='YoutubeSearch', webpage_url=value), download=False)
        with patch.object(worker, 'configure_ytdlp_safety'), patch.object(yt_dlp.YoutubeDL, 'extract_info', extract):
            result = worker.run_ytdlp(self.request(input='evening music', kind='inspect'))
        self.assertEqual(result['results'][0]['duration'], 28800)
        self.assertEqual(result['results'][1]['source'], 'YouTube Music')
        self.assertEqual(result['results'][1]['mediaType'], 'audio')
        self.assertEqual(result['results'][1]['url'], 'https://music.youtube.com/watch?v=abcdefghij1')
        self.assertTrue(any(item['title'] == 'Live result' for item in result['results']))
        self.assertEqual(len(targets), 2)
        self.assertIn('#songs', targets[1])

    def test_search_survives_one_provider_failure(self):
        def extract(_ydl, value, download=False):
            if value.startswith('ytsearch'):
                raise yt_dlp.utils.DownloadError('HTTP Error 429')
            return {'entries': [dict(id='abcdefghij1', title='Available song', _type='url',
                                     url='https://www.youtube.com/watch?v=abcdefghij1')]}
        with patch.object(worker, 'configure_ytdlp_safety'), patch.object(yt_dlp.YoutubeDL, 'extract_info', extract):
            result = worker.run_ytdlp(self.request(input='evening music', kind='inspect'))
        self.assertEqual(result['results'][0]['source'], 'YouTube Music')

    def test_real_search_pagination_and_thumbnail_lists(self):
        def extract(ydl, value, download=False, **unused):
            entries = [dict(_type='url', ie_key='Youtube', id=f'video{i:06}', title=f'Result {i}',
                            url=f'https://www.youtube.com/watch?v=video{i:06}',
                            thumbnails=[{'url':f'https://i.ytimg.com/vi/video{i:06}/small.jpg', 'width':120, 'height':90},
                                        {'url':f'https://i.ytimg.com/vi/video{i:06}/hqdefault.jpg', 'width':480, 'height':360}])
                       for i in range(18)]
            return ydl.process_ie_result(dict(_type='playlist', id='search', title='Search', entries=entries,
                extractor='youtube:search', extractor_key='YoutubeSearch', webpage_url=value), download=False)
        with patch.object(worker, 'configure_ytdlp_safety'), patch.object(yt_dlp.YoutubeDL, 'extract_info', extract):
            pages = [worker.run_ytdlp(self.request(input='test clips', kind='inspect', searchPage=page)) for page in range(4)]
        self.assertEqual([len(page['results']) for page in pages], [16, 16, 4, 0])
        self.assertEqual([page['searchNextPage'] for page in pages], [1, 2, None, None])
        self.assertFalse({item['url'] for item in pages[0]['results']} & {item['url'] for item in pages[1]['results']})
        self.assertTrue(all(item['thumbnail'].endswith('/hqdefault.jpg') for page in pages for item in page['results']))
        fallback = worker.media_from_info(dict(id='abcdefghijk', url='https://www.youtube.com/watch?v=abcdefghijk'))
        self.assertEqual(fallback['thumbnail'], 'https://i.ytimg.com/vi/abcdefghijk/hqdefault.jpg')
        self.assertIsNone(worker.media_from_info(dict(id='../../private', url='https://www.youtube.com/watch?v=invalid'))['thumbnail'])

    def test_extract_audio_from_combined_video_stream(self):
        result = self.choose([self.video(1080)], 'max', audio=True)
        self.assertEqual(result['acodec'], 'aac')

    def test_selected_long_media_still_obeys_duration_limit(self):
        with patch.object(worker, 'configure_ytdlp_safety'), patch.object(yt_dlp.YoutubeDL, 'extract_info',
                return_value=dict(id='long', title='Long video', duration=28800)):
            with self.assertRaisesRegex(worker.DurationLimitError, '2-hour'):
                worker.run_ytdlp(self.request(kind='inspect'))

    def test_completed_three_hour_recording_and_duration_boundary(self):
        info = dict(self.video(1080), id='YWwf-Og5gSQ',
                    title='Royalwood Homecoming Weekend | Friday Night',
                    webpage_url='https://www.youtube.com/watch?v=YWwf-Og5gSQ',
                    duration=10151, live_status='was_live', is_live=False, tbr=64)

        def extract(ydl, value, download=False):
            # Exercise real yt-dlp format selection and its match_filter, not
            # only the worker's second metadata check. No provider is contacted.
            return ydl.process_ie_result(copy.deepcopy(info), download=False)

        with patch.object(worker, 'configure_ytdlp_safety'), \
                patch.object(yt_dlp.YoutubeDL, 'extract_info', extract):
            request = self.request(input=info['webpage_url'], kind='inspect', maxBytes=2 * 1024**3)
            with self.assertRaisesRegex(worker.DurationLimitError, '2-hour'):
                worker.run_ytdlp(request)
            request.pop('maxDuration')
            result = worker.run_ytdlp(request)
            self.assertEqual(result['media']['duration'], 10151)
            self.assertTrue(worker.verify_result(result, request)['complete'])
            for duration in (14400, 14401, 8 * 3600, 24 * 3600, 115199.9):
                with self.subTest(accepted=duration):
                    info['duration'] = duration
                    self.assertTrue(worker.run_ytdlp(request)['complete'])
            for duration in (115200, 115201):
                with self.subTest(rejected=duration), self.assertRaisesRegex(worker.DurationLimitError, '32-hour'):
                    info['duration'] = duration
                    worker.run_ytdlp(request)
            for status in ('is_live', 'is_upcoming'):
                info.update(duration=60, live_status=status)
                with self.assertRaisesRegex(worker.WorkerError, 'live broadcast'):
                    worker.run_ytdlp(request)

    def test_final_probe_enforces_long_recording_duration(self):
        artifact = self.root / 'media.mp4'
        artifact.write_bytes(b'fixture')
        result = dict(complete=True, filename=artifact.name,
                      media={'mediaType': 'video', 'duration': 10151})
        data = {'streams': [{'codec_type': 'video', 'codec_name': 'h264', 'height': 1080}],
                'format': {'duration': '10151'}}
        request = self.request()
        request.pop('maxDuration')
        with patch.object(worker, 'probe_file', return_value=data), \
                patch.object(worker.subprocess, 'run', return_value=SimpleNamespace(returncode=0)):
            self.assertTrue(worker.verify_result(copy.deepcopy(result), request)['complete'])
            data['format']['duration'] = '115199.9'
            self.assertTrue(worker.verify_result(copy.deepcopy(result), request)['complete'])
            for duration in ('115200', '115201'):
                data['format']['duration'] = duration
                with self.assertRaisesRegex(worker.DurationLimitError, '32-hour'):
                    worker.verify_result(copy.deepcopy(result), request)

    def test_duration_error_survives_worker_envelope_without_provider_details(self):
        request_file = self.root / 'request.json'
        request_file.write_text(json.dumps(self.request()), encoding='utf-8')
        from vortex_race import PUBLIC_ERROR
        for failure, message, category in (
                (worker.DurationLimitError(115200), "This media is at or above Vortex's 32-hour duration limit.", 'duration_limit'),
                (worker.SourceError('private signed URL https://example.com/?token=secret'), PUBLIC_ERROR, 'unavailable')):
            self.events.seek(0)
            self.events.truncate()
            with patch.object(sys, 'argv', ['vortex_worker.py', '--request', str(request_file)]), \
                    patch('vortex_network.install_network_guard'), patch.object(worker.logging, 'disable'), \
                    patch.object(worker, 'run', side_effect=failure):
                self.assertEqual(worker.main(), 1)
            self.assertEqual(json.loads(self.events.getvalue()), {'error': message, 'category': category})

    def test_youtube_music_selection_preserves_music_url_and_best_audio(self):
        info = dict(self.audio(256), id='abcdefghij1', title='Song', duration=180,
                    webpage_url='https://www.youtube.com/watch?v=abcdefghij1')
        captured = {}
        def extract(ydl, value, download=False):
            captured.update(ydl.params)
            return info
        value = 'https://music.youtube.com/watch?v=abcdefghij1'
        with patch.object(worker, 'configure_ytdlp_safety'), patch.object(yt_dlp.YoutubeDL, 'extract_info', extract):
            result = worker.run_ytdlp(self.request(input=value, kind='inspect', quality='small'))
        self.assertEqual(result['media']['source'], 'YouTube Music')
        self.assertEqual(result['media']['url'], value)
        self.assertEqual(result['media']['mediaType'], 'audio')
        self.assertEqual(captured['format'], worker.format_selector('max', audio=True))

    def test_instagram_reel_enters_parallel_orchestrator(self):
        value = 'https://www.instagram.com/reel/DeOrpiojEW2/?cplk=tracking'
        complete = {'complete': True, 'media': {'title': 'Reel'}}
        import vortex_network
        with patch.object(vortex_network, 'resolve_public'), \
                patch('vortex_race.race', return_value=complete) as race:
            self.assertEqual(worker.run(self.request(input=value)), complete)
            self.assertEqual(race.call_args.args[0]['input'], 'https://www.instagram.com/reel/DeOrpiojEW2/')

    def test_provider_errors_are_specific_without_exposing_signed_urls(self):
        value = 'https://www.instagram.com/reel/DeOrpiojEW2/'
        for detail, expected in [('Login required https://cdn.example/video?secret=private', 'signed-in session'),
                                 ('HTTP Error 429 secret=private', 'limiting requests'),
                                 ('connection timed out secret=private', 'could not be reached')]:
            message = worker.source_error_message(value, RuntimeError(detail))
            self.assertIn(expected, message)
            self.assertNotIn('private', message)
            self.assertIn('Instagram', message)

    def test_gallery_packaging_uses_safe_flat_names_and_size_limits(self):
        class FakeResponse:
            headers = {'Content-Length': '3'}
            def __enter__(self): return self
            def __exit__(self, *_unused): return False
            def raise_for_status(self): pass
            def iter_content(self, _size): yield b'img'
        session = SimpleNamespace(get=lambda *_args, **_kwargs: FakeResponse())
        files = [{'url': 'https://media.example.com/one.jpg', 'extension': 'jpg',
                  'metadata': {'title': '../../not-a-path', 'width': 120, 'height': 80}, 'session': session},
                 {'url': 'https://media.example.com/two.png', 'extension': 'png', 'metadata': {}, 'session': session}]
        with patch.object(worker, 'collect_gallery', return_value=files):
            result = worker.run_gallery(self.request(input='https://instagram.com/p/example'))
        self.assertEqual(result['filename'], 'gallery.zip')
        self.assertEqual(result['media']['itemCount'], 2)
        self.assertEqual(result['results'], [result['media']])
        with zipfile.ZipFile(self.root / result['filename']) as archive:
            self.assertEqual(archive.namelist(), ['gallery-001.jpg', 'gallery-002.png'])
            self.assertEqual(archive.read('gallery-001.jpg'), b'img')
        with patch.object(worker, 'collect_gallery', return_value=files):
            with self.assertRaisesRegex(worker.WorkerError, 'size limit'):
                worker.run_gallery(self.request(input='https://instagram.com/p/example', maxBytes=2))


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg and ffprobe required for real conversion checks')
class VortexConversionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ffmpeg = shutil.which('ffmpeg')
        self.output = patch.object(worker, 'EVENT_STREAM', io.StringIO())
        self.output.start()
        self.source = self.root / 'source.webm'
        subprocess.run([self.ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=96x64:rate=12',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000', '-t', '1',
                        '-c:v', 'libvpx-vp9', '-threads', '1', '-c:a', 'libopus', str(self.source)],
                       check=True, capture_output=True, timeout=30)

    def tearDown(self):
        self.output.stop()
        self.temp.cleanup()

    def request(self, **changes):
        return dict(directory=str(self.root), ffmpeg=self.ffmpeg, quality='max', maxBytes=1000000, **changes)

    def test_real_video_and_audio_exports_have_requested_containers_and_codecs(self):
        for extension, mode, video_codec, audio_codec in [('mp4', 'video', 'h264', 'aac'),
                ('mov', 'video', 'h264', 'aac'), ('m4a', 'audio', None, 'aac'),
                ('mp3', 'audio', None, 'mp3'), ('wav', 'audio', None, 'pcm_s16le')]:
            with self.subTest(extension=extension):
                artifact = self.root / f'input-{extension}.webm'
                shutil.copyfile(self.source, artifact)
                media = dict(mediaType='video', duration=1, url='https://www.youtube.com/watch?v=abcdefghijk')
                path = worker.export_media(artifact, media, self.request(downloadMode=mode,
                    **{'videoFormat' if mode == 'video' else 'audioFormat':extension}), stem='result-' + extension)
                self.assertEqual(path.suffix, '.' + extension)
                self.assertFalse(artifact.exists())
                data = worker.probe_file(path, self.ffmpeg, self.root)
                streams = {stream['codec_type']:stream['codec_name'] for stream in data['streams']}
                self.assertEqual(streams.get('video'), video_codec)
                self.assertEqual(streams['audio'], audio_codec)
                self.assertEqual(media['ext'], extension)
                self.assertEqual(media['acodec'], audio_codec)
                if mode == 'audio':
                    self.assertEqual(media['mediaType'], 'audio')
                    self.assertIsNone(media['width'])
                else:
                    self.assertEqual((media['width'], media['height']), (96, 64))
                self.assertGreater(path.stat().st_size, 0)

    def test_short_vp9_reel_converts_with_production_two_gib_allowance(self):
        source = self.root / 'reel.mp4'
        subprocess.run([self.ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=540x960:rate=12',
                        '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000', '-t', '10',
                        '-c:v', 'libvpx-vp9', '-deadline', 'realtime', '-cpu-used', '8', '-threads', '2',
                        '-c:a', 'aac', str(source)], check=True, capture_output=True, timeout=60)
        request = dict(directory=str(self.root), ffmpeg=self.ffmpeg, kind='download',
                       downloadMode='video', videoFormat='mp4', quality='balanced',
                       maxBytes=2 * 1024**3, expectedDuration=10)
        media = dict(mediaType='video', duration=10)
        with patch.object(worker.subprocess, 'Popen', wraps=subprocess.Popen) as popen:
            output = worker.export_media(source, media, request)
        command = next(call.args[0] for call in popen.call_args_list if '-progress' in call.args[0])
        rate = int(command[command.index('-maxrate') + 1])
        buffer_size = int(command[command.index('-bufsize') + 1])
        self.assertEqual(buffer_size, 2 * rate)
        self.assertLessEqual(buffer_size, 2**31 - 1)
        worker.verify_result(dict(complete=True, media=media, filename=output.name), request)
        self.assertEqual((media['width'], media['height']), (540, 960))
        self.assertEqual((media['vcodec'], media['acodec']), ('h264', 'aac'))
        self.assertAlmostEqual(media['duration'], 10, delta=.1)
        self.assertLessEqual(output.stat().st_size, request['maxBytes'])

    def test_avc_uses_stream_copy_and_vp9_uses_faster_parallel_encode(self):
        # Exercise the actual FFmpeg commands and codec checks, not only a
        # fabricated CLI string. Keep decoding/encoding entirely local.
        h264 = self.root / 'h264-input.mp4'
        subprocess.run([self.ffmpeg, '-v', 'error', '-i', str(self.source),
                        '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                        '-c:a', 'aac', str(h264)],
                       check=True, capture_output=True, timeout=30)
        original_popen = subprocess.Popen
        commands = []

        def record_command(command, *args, **kwargs):
            commands.append(command)
            return original_popen(command, *args, **kwargs)

        with patch.object(worker.subprocess, 'Popen', side_effect=record_command), \
                patch.object(worker.os, 'cpu_count', return_value=32):
            copied = worker.export_media(h264, {'mediaType':'video', 'duration':1},
                                         self.request(), stem='copied')
        copy_command = next(cmd for cmd in commands if '-progress' in cmd)
        self.assertEqual(copy_command[copy_command.index('-c:v') + 1], 'copy')
        self.assertEqual(worker.probe_file(copied, self.ffmpeg, self.root)['streams'][0]['codec_name'], 'h264')

        commands.clear()
        vp9 = self.root / 'vp9-input.webm'
        shutil.copyfile(self.source, vp9)
        with patch.object(worker.subprocess, 'Popen', side_effect=record_command), \
                patch.object(worker.os, 'cpu_count', return_value=32):
            converted = worker.export_media(vp9, {'mediaType':'video', 'duration':1},
                                            self.request(), stem='encoded')
        encode_command = next(cmd for cmd in commands if '-progress' in cmd)
        self.assertEqual(encode_command[encode_command.index('-c:v') + 1], 'libx264')
        self.assertEqual(encode_command[encode_command.index('-preset') + 1], 'veryfast')
        self.assertEqual(encode_command[encode_command.index('-threads') + 1], '8')
        self.assertEqual(worker.probe_file(converted, self.ffmpeg, self.root)['streams'][0]['codec_name'], 'h264')

    def test_no_audio_and_oversize_exports_fail_instead_of_returning_invalid_files(self):
        silent = self.root / 'silent.webm'
        subprocess.run([self.ffmpeg, '-v', 'error', '-i', str(self.source), '-an', '-c:v', 'copy', str(silent)],
                       check=True, capture_output=True, timeout=30)
        with self.assertRaisesRegex(worker.WorkerError, 'no audio track'):
            worker.export_media(silent, {'mediaType':'video'}, self.request(downloadMode='audio'))
        request = self.request(downloadMode='audio', audioFormat='wav')
        request['maxBytes'] = 100
        with self.assertRaisesRegex(worker.WorkerError, 'size limit'):
            worker.export_media(self.source, {'mediaType':'video'}, request)
        with self.assertRaises(worker.WorkerError):
            worker.export_media(self.root.parent / 'outside.webm', {}, self.request())

    def test_failed_ffmpeg_conversion_has_a_distinct_safe_category(self):
        broken = self.root / 'broken.mp4'
        broken.write_bytes(b'invalid media')
        with self.assertRaises(worker.WorkerError) as raised:
            worker.export_media(broken, {'mediaType': 'video', 'duration': 10}, self.request())
        self.assertEqual(worker.error_category(raised.exception), 'conversion_failed')
        self.assertNotIn(str(broken), str(raised.exception))

    def test_gallery_videos_are_converted_inside_the_zip_too(self):
        content = self.source.read_bytes()
        class Response:
            headers = {'Content-Length':str(len(content)), 'Content-Type':'video/webm'}
            def __enter__(self): return self
            def __exit__(self, *_args): return False
            def raise_for_status(self): pass
            def iter_content(self, _size): yield content
        files = [dict(url='https://cdn.example.com/video.webm', metadata={'title':'Gallery video'},
                      extension='webm', session=SimpleNamespace(get=lambda *_args, **_kwargs:Response())) for _ in range(2)]
        with patch.object(worker, 'collect_gallery', return_value=files), patch.object(worker, 'safe_url', side_effect=lambda value:value):
            result = worker.run_gallery(self.request(input='https://instagram.com/p/gallery', kind='download'))
        with zipfile.ZipFile(self.root / result['filename']) as archive:
            self.assertEqual(archive.namelist(), ['export-001.mp4', 'export-002.mp4'])
            artifact = self.root / 'check.mp4'
            artifact.write_bytes(archive.read('export-001.mp4'))
        codecs = {s['codec_name'] for s in worker.probe_file(artifact, self.ffmpeg, self.root)['streams']}
        self.assertEqual(codecs, {'h264', 'aac'})


if __name__ == '__main__':
    unittest.main()
