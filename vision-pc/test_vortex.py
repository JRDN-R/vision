"""Offline Vortex integration checks using real, locally signed Firebase tokens.

No source site, media service, or paid provider is contacted by these tests.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from html import unescape
import os
from pathlib import Path
import re
import socket
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives.asymmetric import rsa
import jwt

import server
import vortex


class VortexAccountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.signing_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        self.enterContext(patch.object(server.membership, 'created_before_cutoff', return_value=True))
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ffmpeg = self.root / 'ffmpeg'
        self.ffmpeg.touch()
        self.config = self.root / 'config.json'
        self.config.write_text(json.dumps({
            'token': 'a' * 48, 'publicAccess': True, 'ffmpeg': str(self.ffmpeg),
            'firebaseAuth': {'enabled': True, 'projectId': 'visionboard-api'},
        }), encoding='utf-8')
        server.configure(self.config)
        server.app.config['TESTING'] = True
        self.service = server.vortex
        self.client = server.app.test_client()
        identity = server.app.config['FIREBASE_IDENTITY']
        identity._keys = {'vortex-test': self.signing_key.public_key()}
        identity._expires = time.monotonic() + 3600
        self.alice, self.bob = self.headers('alice'), self.headers('bob')
        self.legacy = {'Authorization': 'Bearer ' + 'a' * 48}
        self.dns = patch.object(socket, 'getaddrinfo', return_value=[
            (socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443)),
        ])
        self.dns.start()
        self.disk = patch('vortex.shutil.disk_usage', return_value=SimpleNamespace(free=100 * 1024 ** 3))
        self.disk.start()

    def tearDown(self):
        self.service.close()
        self.dns.stop()
        self.disk.stop()
        self.temp.cleanup()

    def headers(self, uid):
        now = int(time.time())
        claims = {
            'sub': uid, 'aud': 'visionboard-api',
            'iss': 'https://securetoken.google.com/visionboard-api',
            'exp': now + 3600, 'iat': now - 1, 'auth_time': now - 10,
            'firebase': {'sign_in_provider': 'google.com'},
        }
        token = jwt.encode(claims, self.signing_key, algorithm='RS256', headers={'kid': 'vortex-test'})
        return {'Authorization': 'Bearer ' + token, 'Origin': 'https://jrdn-r.github.io'}

    def submit(self, headers=None, **changes):
        payload = {'input': 'https://www.youtube.com/watch?v=abcdefghijk',
                   'kind': 'download', 'quality': 'balanced', 'requestId': 'vortex-test-1'}
        payload.update(changes)
        return self.client.post('/api/vortex/jobs', json=payload,
                                headers=self.alice if headers is None else headers)

    def accepted(self, **changes):
        response = self.submit(**changes)
        self.assertEqual(response.status_code, 202, response.json)
        return response.json['id']

    def agent(self, op, token, *, remote='127.0.0.1', headers=None, **fields):
        return self.client.post('/api/vortex/profile-agent', json=dict(op=op, token=token, **fields),
                                headers={'Host': '127.0.0.1:8765', **(headers or {})},
                                environ_overrides={'REMOTE_ADDR': remote})

    def pair_browser(self, owner, provider='facebook'):
        code = self.client.post('/api/vortex/profiles', headers=owner, json={'provider': provider}).json['code']
        self.assertEqual(self.agent('check', code).json['provider'], provider)
        paired = self.agent('connect', code)
        self.assertEqual(paired.status_code, 200, paired.json)
        self.assertEqual(self.agent('connect', code).status_code, 403)
        return paired.json['secret']

    def test_profile_pairing_requires_local_helper_and_expires(self):
        path = '/api/vortex/profiles'
        self.assertEqual(self.client.post(path, headers=self.alice,
                                         json={'provider': 'facebook', 'password': 'forbidden'}).status_code, 400)
        response = self.client.post(path, headers=self.alice, json={'provider': 'instagram'})
        self.assertEqual(response.status_code, 200, response.json)
        self.assertIn('no-store', response.headers['Cache-Control'])
        code = response.json['code']
        for headers in [{'Host': 'server.example.org'}, {'Origin': 'https://jrdn-r.github.io'},
                        {'X-Forwarded-For': '127.0.0.1'}, {'Sec-Fetch-Site': 'same-origin'}]:
            self.assertEqual(self.agent('connect', code, headers=headers).status_code, 403)
        self.assertEqual(self.agent('connect', code, remote='198.51.100.9').status_code, 403)
        self.assertEqual(self.agent('check', code).json['provider'], 'instagram')
        with patch('vortex_profiles.time.monotonic', return_value=time.monotonic() + response.json['expiresIn'] + 1):
            self.assertEqual(self.agent('connect', code).status_code, 403)
        self.assertEqual(self.client.get(path, headers=self.alice).json['linked'], [])

    def test_profile_claim_is_account_bound_and_only_worker_stdin_receives_signed_url(self):
        path = '/api/vortex/profiles'
        post = 'https://www.facebook.com/share/v/abc123/'
        media = 'https://video.xx.fbcdn.net/v/demo.mp4?oh=private%2Fsignature&tag=sd'
        alice = self.pair_browser(self.alice)
        self.assertEqual(self.client.get(path, headers=self.alice).json, {'linked': ['facebook']})
        self.assertEqual(self.client.get(path, headers=self.bob).json, {'linked': []})
        with patch.object(self.service, 'capability', return_value={'ready': True, 'engines': {'yt-dlp': True}}):
            job = self.accepted(kind='inspect', input=post + '?ref=discard')
            row = self.service.row(job)
            self.assertEqual(row['engine'], 'profile:' + self.service.profiles.binding('firebase:alice', 'facebook'))
            # Request JSON cannot opt another user into Alice's profile.
            other = self.accepted(headers=self.bob, input=post, engine=row['engine'], profileMedia=True)
            self.assertFalse(self.service.row(other)['engine'].startswith('profile:'))
        bob = self.pair_browser(self.bob)
        with server.connect_db() as db:
            db.execute("UPDATE vortex_jobs SET status='processing' WHERE id=?", (job,))
        self.service.stop.clear()
        child = MagicMock(returncode=0)
        captured = {}

        def start(args, **kwargs):
            captured['request'] = json.loads(Path(args[-1]).read_text(encoding='utf-8'))
            captured['args'] = args
            captured['stdin'] = kwargs['stdin']
            kwargs['stdout'].write((json.dumps(dict(complete=True, media={'url': post})) + '\n').encode())
            kwargs['stdout'].flush()
            return child

        with patch('vortex.WindowsJob'), patch.object(self.service, 'terminate'), \
                patch('vortex.subprocess.Popen', side_effect=start), ThreadPoolExecutor(max_workers=1) as executor:
            task = executor.submit(self.service.process, row)
            try:
                deadline = time.monotonic() + 5
                while True:
                    claim = self.agent('poll', alice).json
                    if claim or task.done() or time.monotonic() > deadline:
                        break
                    time.sleep(.02)
                self.assertEqual(claim['post'], post)
                self.assertEqual(self.agent('poll', alice).json, {})
                self.assertEqual(self.agent('poll', bob).json, {})
                result = {'task': claim['task'], 'url': media}
                self.assertEqual(self.agent('result', bob, **result).status_code, 409)
                self.assertEqual(self.agent('result', alice, **result).status_code, 200)
                task.result(timeout=5)
                self.assertEqual(self.agent('result', alice, **result).status_code, 409)
            finally:
                self.service.stop.set()
        self.assertEqual(self.service.row(job)['status'], 'complete')
        self.assertIs(captured['request']['profileMedia'], True)
        self.assertEqual(captured['stdin'], subprocess.PIPE)
        child.stdin.write.assert_called_once_with(media.encode() + b'\n')
        history = self.client.get('/api/vortex/jobs', headers=self.alice).get_data(as_text=True)
        for secret in (alice, bob, 'fbcdn.net', 'private%2Fsignature', row['engine']):
            self.assertNotIn(secret, history + json.dumps(captured))
        self.assertEqual(self.client.delete(path, headers=self.alice, json={'provider': 'facebook'}).status_code, 200)
        self.assertEqual(self.agent('poll', alice).status_code, 403)
        self.assertEqual(self.agent('poll', bob).status_code, 200)
        with self.assertRaises(vortex.ProfileError):
            self.service.profiles.resolve(row)

    def complete(self, job, content=b'private-media-bytes', title='Private media'):
        directory = self.service.root / job
        directory.mkdir(exist_ok=True)
        (directory / 'media.mp4').write_bytes(content)
        with server.connect_db() as db:
            db.execute("UPDATE vortex_jobs SET status='processing' WHERE id=?", (job,))
        self.service._event(job, {'media': {'title': title, 'source': 'YouTube'}})
        self.assertTrue(self.service._finish(job, {'filename': 'media.mp4'}))
        return self.service.row(job)

    def test_owner_reporting_reads_existing_jobs_without_exposing_media(self):
        from activity_dashboard import public_id
        self.client.get('/api/vortex/capabilities',headers=self.bob)
        with patch.object(self.service,'capability',return_value={'ready':True,'engines':{'yt-dlp':True}}):
            job=self.accepted()
        self.complete(job)
        self.assertEqual(self.client.get('/api/admin/vortex',headers=self.alice).status_code,403)
        (Path(server.app.config['DATA_DIR'])/'activity-admins.json').write_text(json.dumps({'uids':['firebase:alice']}))
        response=self.client.get('/api/admin/vortex',headers=self.alice)
        self.assertEqual(response.status_code,200,response.json)
        self.assertIn('no-store',response.headers['Cache-Control'])
        self.assertEqual(response.json['totals']['readyDownloads'],1)
        self.assertEqual(response.json['jobs'][0]['id'],job)
        for secret in ('private-media-bytes','Private media','youtube.com','media.mp4','firebase:alice'):
            self.assertNotIn(secret,response.get_data(as_text=True))
        self.assertEqual(self.client.get('/api/admin/vortex',headers=self.bob).status_code,403)
        scoped=self.client.get('/api/admin/vortex?user='+public_id('firebase:bob'),headers=self.alice)
        self.assertEqual(scoped.json['jobs'],[])
        activity=self.client.get('/api/admin/activity?module=vortex',headers=self.alice).json
        self.assertEqual([event['kind'] for event in activity['events']],['vortex_finished','vortex_submitted'])
        self.assertEqual(activity['events'][0]['details']['app'],'vortex')

    def test_all_routes_require_account_and_reject_installation_access(self):
        trial = self.client.post('/api/trial/start', json={'deviceId': 'd' * 64},
                                 headers={'Origin': 'https://jrdn-r.github.io'},
                                 environ_base={'REMOTE_ADDR': '198.51.100.4'})
        self.assertEqual(trial.status_code, 403, trial.json)
        guest = {'Authorization': 'Bearer trial_retired'}
        endpoints = [
            ('get', '/api/vortex/profiles', None),
            ('post', '/api/vortex/profiles', {'provider': 'facebook'}),
            ('delete', '/api/vortex/profiles', {'provider': 'facebook'}),
            ('get', '/api/vortex/capabilities', None),
            ('get', '/api/vortex/jobs', None),
            ('post', '/api/vortex/jobs', {'input': 'test', 'kind': 'inspect', 'requestId': 'blocked'}),
            ('get', '/api/vortex/jobs/' + 'a' * 24, None),
            ('post', '/api/vortex/jobs/' + 'a' * 24 + '/cancel', {}),
            ('delete', '/api/vortex/jobs/' + 'a' * 24, None),
            ('post', '/api/vortex/jobs/' + 'a' * 24 + '/ticket', {}),
            ('get', '/api/vortex/jobs/' + 'a' * 24 + '/file', None),
        ]
        for method, path, body in endpoints:
            for headers in ({}, self.legacy, guest):
                with self.subTest(method=method, path=path, legacy=bool(headers)):
                    response = getattr(self.client, method)(path, headers=headers,
                        **({'json': body} if body is not None else {}))
                    self.assertIn(response.status_code, (401, 403), response.json)
        # A private-PC installation without Firebase must not silently create
        # shared Vortex history under the installation's connection key.
        with patch.dict(server.app.config, FIREBASE_IDENTITY=None):
            self.assertIn(self.submit(headers=self.legacy).status_code, (401, 403))

    def test_release_version_matches_sidebar_and_cached_assets(self):
        self.assertRegex(vortex.VORTEX_VERSION, r'^\d{1,4}\.\d{1,4}\.\d{1,4}$')
        html = (Path(__file__).resolve().parents[1] / 'vortex' / 'index.html').read_text(encoding='utf-8')
        label = re.search(r'id="vortexVersion"[^>]*>([^<]+)</span>', html)
        self.assertIsNotNone(label)
        self.assertEqual(label.group(1), 'v' + vortex.VORTEX_VERSION)
        self.assertIn('aria-label="Vortex web app version ' + vortex.VORTEX_VERSION + '"', html)
        for asset in ('app.js', 'sidebar-brand.css', 'vortex.css'):
            # A frontend-only revision can bust caches independently of the
            # server release, while the v parameter must still match the label.
            reference = re.search(r'(?:src|href)="(\.\./web/vortex/' + re.escape(asset) + r'\?[^\"]+)"', html)
            self.assertIsNotNone(reference, asset)
            query = parse_qs(urlsplit(unescape(reference.group(1))).query)
            self.assertEqual(query.get('v'), [vortex.VORTEX_VERSION], asset)
        app = (Path(__file__).resolve().parents[1] / 'web' / 'vortex' / 'app.js').read_text(encoding='utf-8')
        auth = re.search(r"from '(\./auth\.js\?[^']+)';", app)
        self.assertIsNotNone(auth)
        self.assertEqual(parse_qs(urlsplit(auth.group(1)).query).get('v'), [vortex.VORTEX_VERSION])

    def test_authenticated_version_reporting_does_not_enqueue_work(self):
        for route in ('/api/vortex/jobs?kind=download', '/api/vortex/capabilities'):
            response = self.client.get(route, headers=self.alice)
            self.assertEqual(response.status_code, 200, response.json)
            self.assertEqual(response.json['vortexVersion'], vortex.VORTEX_VERSION)
        with server.connect_db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM vortex_jobs').fetchone()[0], 0)

    def test_history_status_mutations_and_file_routes_are_uid_isolated(self):
        job = self.accepted()
        own = self.client.get('/api/vortex/jobs', headers=self.alice)
        self.assertEqual(own.status_code, 200, own.json)
        self.assertIn(job, json.dumps(own.json))
        other = self.client.get('/api/vortex/jobs', headers=self.bob)
        self.assertEqual(other.status_code, 200, other.json)
        self.assertNotIn(job, json.dumps(other.json))
        for method, suffix in [('get', ''), ('post', '/cancel'), ('delete', ''),
                               ('post', '/ticket'), ('get', '/file')]:
            with self.subTest(method=method, suffix=suffix):
                response = getattr(self.client, method)('/api/vortex/jobs/' + job + suffix,
                                                       headers=self.bob)
                self.assertEqual(response.status_code, 404, response.json)
                self.assertNotIn('abcdefghijk', response.get_data(as_text=True))
        self.assertEqual(self.client.get('/api/vortex/jobs/' + job, headers=self.alice).status_code, 200)

    def test_request_receipts_are_idempotent_conflict_aware_and_uid_scoped(self):
        first = self.accepted()
        again = self.submit()
        self.assertEqual(again.status_code, 202, again.json)
        self.assertEqual(again.json['id'], first)
        for change in ({'quality': 'max'}, {'kind': 'inspect'},
                       {'downloadMode':'audio'}, {'videoFormat':'mov'}, {'audioFormat':'mp3'},
                       {'input': 'https://www.youtube.com/watch?v=other123456'}):
            with self.subTest(change=change):
                self.assertEqual(self.submit(**change).status_code, 409)
        other = self.submit(headers=self.bob)
        self.assertEqual(other.status_code, 202, other.json)
        self.assertNotEqual(other.json['id'], first)

    def test_invalid_requests_do_not_create_jobs(self):
        payloads = [None, [], 'text', {}, {'input': ' '},
                    {'input': 'x', 'kind': 'unknown', 'requestId': 'x'},
                    {'input': 'x', 'quality': 'lossless', 'requestId': 'x'},
                    {'input': 'x', 'kind': 'download', 'requestId': '../escape'},
                    {'input': ['https://youtube.com'], 'requestId': 'x'},
                    {'input': 'x' * 9000, 'requestId': 'x'}]
        payloads += [dict(input='test', kind='inspect', **change) for change in (
            {'videoFormat':'mkv'}, {'videoFormat':'best'}, {'audioFormat':'opus'}, {'downloadMode':'any'},
            {'videoFormat':'../../private'}, {'searchPage':True}, {'searchPage':-1}, {'searchPage':50}, {'searchPage':'1'})]
        payloads += [dict(input='https://youtube.com/watch?v=abcdefghijk', kind='inspect', searchPage=1)]
        for payload in payloads:
            with self.subTest(payload=str(payload)[:80]):
                response = self.client.post('/api/vortex/jobs', json=payload, headers=self.alice)
                self.assertEqual(response.status_code, 400, response.json)
        self.assertNotIn('abcdefghijk', json.dumps(self.client.get('/api/vortex/jobs', headers=self.alice).json))

    def test_output_options_and_search_page_survive_restart_with_account_isolation(self):
        response = self.submit(kind='inspect', input='test clips', searchPage=1, videoFormat='mov', audioFormat='mp3')
        self.assertEqual(response.status_code, 202, response.json)
        job = response.json['id']
        self.service.initialize()  # Repeated migrations preserve accepted jobs.
        with server.connect_db() as db:
            db.execute("UPDATE vortex_jobs SET status='processing' WHERE id=?", (job,))
        self.service._event(job, {'searchNextPage':2, 'results':[{'title':'Next result'}]})
        self.service._finish(job, {})
        result = self.client.get('/api/vortex/jobs/' + job, headers=self.alice).json
        self.assertEqual((result['searchPage'], result['searchNextPage'], result['videoFormat'], result['audioFormat']), (1, 2, 'mov', 'mp3'))
        self.assertEqual(self.client.get('/api/vortex/jobs/' + job, headers=self.bob).status_code, 404)
        self.assertEqual(self.submit(kind='inspect', input='test clips', searchPage=2, videoFormat='mov', audioFormat='mp3').status_code, 409)

    def test_cancel_queued_job_persists_after_recovery_and_keeps_receipt(self):
        job = self.accepted()
        response = self.client.post('/api/vortex/jobs/' + job + '/cancel', headers=self.alice)
        self.assertEqual(response.status_code, 200, response.json)
        self.assertEqual(response.json['status'], 'cancelled')
        self.service.recover()
        current = self.client.get('/api/vortex/jobs/' + job, headers=self.alice)
        self.assertEqual(current.json['status'], 'cancelled')
        self.assertEqual(self.submit().json['id'], job)
        self.assertEqual(self.submit().json['status'], 'cancelled')

    def test_completion_retains_for_exactly_five_days_and_stale_bytes_are_blocked(self):
        job = self.accepted()
        row = self.complete(job)
        self.assertEqual(row['expires_at'] - row['completed_at'], 5 * 24 * 60 * 60)
        self.assertEqual(row['output_size'], len(b'private-media-bytes'))
        ticket = self.client.post('/api/vortex/jobs/' + job + '/ticket', headers=self.alice)
        self.assertEqual(ticket.status_code, 200, ticket.json)
        # The expiry check must run on reads even before the cleanup worker wakes.
        with server.connect_db() as db:
            db.execute('UPDATE vortex_jobs SET expires_at=? WHERE id=?', (time.time() - 1, job))
        for headers, path in [(self.alice, '/api/vortex/jobs/' + job + '/file'), ({}, ticket.json['url'])]:
            self.assertEqual(self.client.get(path, headers=headers).status_code, 410)
        state = self.client.get('/api/vortex/jobs/' + job, headers=self.alice).json
        self.assertEqual(state['status'], 'expired')
        self.assertFalse(state['resultReady'])
        self.assertTrue((self.service.root / job / 'media.mp4').exists())
        self.service.sweep()
        self.assertFalse((self.service.root / job).exists())
        self.assertEqual(self.service.row(job)['status'], 'expired')
        self.assertIsNone(self.service.row(job)['filename'])

    def test_file_tickets_are_scoped_short_lived_and_invalidated_by_deletion(self):
        job = self.accepted()
        self.complete(job, title='Example\r\nInjected: bad/../../title')
        minted = self.client.post('/api/vortex/jobs/' + job + '/ticket', headers=self.alice)
        self.assertEqual(minted.status_code, 200, minted.json)
        self.assertLessEqual(minted.json['expiresAt'] - time.time(), 300)
        url = minted.json['url']
        query = url.split('?', 1)[1]
        with self.client.get(url, headers={'Range': 'bytes=0-6'}) as response:
            self.assertEqual(response.status_code, 206)
            self.assertEqual(response.data, b'private')
            self.assertEqual(response.headers['Referrer-Policy'], 'no-referrer')
            self.assertNotIn('Injected', response.headers)
            self.assertNotIn('\r', response.headers['Content-Disposition'])
        with self.client.head(url) as response:
            self.assertEqual(response.status_code, 200)
        other = self.accepted(requestId='second-ticket-job')
        self.complete(other)
        self.assertEqual(self.client.get('/api/vortex/jobs/' + other + '/file?' + query).status_code, 401)
        for method, path in [('get', '/api/vortex/jobs'), ('get', '/api/vortex/jobs/' + job),
                             ('post', '/api/vortex/jobs/' + job + '/cancel'),
                             ('delete', '/api/vortex/jobs/' + job), ('get', '/api/projects')]:
            self.assertEqual(getattr(self.client, method)(path + '?' + query).status_code, 401)
        changed = url[:-1] + ('0' if url[-1] != '0' else '1')
        self.assertEqual(self.client.get(changed).status_code, 401)
        with patch('vortex.time.time', return_value=minted.json['expiresAt'] + 1):
            self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.delete('/api/vortex/jobs/' + job, headers=self.alice).status_code, 200)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertFalse((self.service.root / job).exists())

    def test_output_traversal_and_symlink_cannot_serve_external_files(self):
        job = self.accepted()
        self.complete(job)
        secret = self.root / 'outside.txt'
        secret.write_text('OUTSIDE_SECRET', encoding='utf-8')
        for filename in ('../../outside.txt', str(secret), '..\\outside.txt'):
            with self.subTest(filename=filename), server.connect_db() as db:
                db.execute('UPDATE vortex_jobs SET filename=? WHERE id=?', (filename, job))
            response = self.client.get('/api/vortex/jobs/' + job + '/file', headers=self.alice)
            self.assertEqual(response.status_code, 410)
            self.assertNotIn('OUTSIDE_SECRET', response.get_data(as_text=True))
        try:
            (self.service.root / job / 'linked.txt').symlink_to(secret)
        except OSError:
            return  # Windows may not permit developer symlinks.
        with server.connect_db() as db:
            db.execute("UPDATE vortex_jobs SET filename='linked.txt' WHERE id=?", (job,))
        self.assertEqual(self.client.get('/api/vortex/jobs/' + job + '/file', headers=self.alice).status_code, 410)

    def test_restart_recovers_partial_work_but_preserves_completed_downloads(self):
        completed = self.accepted()
        self.complete(completed)
        interrupted = self.accepted(requestId='interrupted')
        abandoned = self.service.root / interrupted
        abandoned.mkdir()
        (abandoned / 'partial.mp4').write_bytes(b'partial')
        with server.connect_db() as db:
            db.execute("UPDATE vortex_jobs SET status='processing',attempts=1,progress=47 WHERE id=?", (interrupted,))
        server.configure(self.config)
        self.service.recover()
        row = self.service.row(interrupted)
        self.assertEqual(row['status'], 'queued')
        self.assertIsNone(row['progress'])
        self.assertFalse(abandoned.exists())
        self.assertEqual(self.service.row(completed)['status'], 'complete')
        self.assertEqual((self.service.root / completed / 'media.mp4').read_bytes(), b'private-media-bytes')
        with server.connect_db() as db:
            db.execute("UPDATE vortex_jobs SET status='processing',attempts=3 WHERE id=?", (interrupted,))
        self.service.recover()
        self.assertEqual(self.service.row(interrupted)['status'], 'error')

    def test_late_completion_cannot_overwrite_cancel_or_delete(self):
        job = self.accepted()
        directory = self.service.root / job
        directory.mkdir()
        (directory / 'media.mp4').write_bytes(b'late-file')
        with server.connect_db() as db:
            db.execute("UPDATE vortex_jobs SET status='processing' WHERE id=?", (job,))
        self.assertEqual(self.client.post('/api/vortex/jobs/' + job + '/cancel', headers=self.alice).status_code, 200)
        self.assertFalse(self.service._finish(job, {'filename': 'media.mp4'}))
        self.assertEqual(self.client.get('/api/vortex/jobs/' + job + '/file', headers=self.alice).status_code, 410)
        self.assertEqual(self.client.delete('/api/vortex/jobs/' + job, headers=self.alice).status_code, 200)
        self.assertFalse(self.service._finish(job, {'filename': 'media.mp4'}))
        self.service.recover()
        self.assertFalse(directory.exists())

    def test_builtin_media_fallback_not_blocked_when_optional_tools_missing(self):
        with patch('vortex.importlib.machinery.PathFinder.find_spec', return_value=None), \
             patch('vortex.importlib.util.find_spec', return_value=None):
            capability = self.service.capability()
        self.assertTrue(capability['ready'])
        self.assertEqual(capability['maxDuration'], 115200)
        self.assertTrue(capability['engines']['page-media'])
        self.assertFalse(capability['engines']['yt-dlp'])
        with patch.object(self.service, 'capability', return_value=capability):
            result = self.submit(input='https://cdn.example.com/download?id=123',
                                 requestId='builtin-public')
        self.assertEqual(result.status_code, 202, result.json)

    def test_unknown_progress_and_specialist_unavailability_are_truthful(self):
        job = self.accepted()
        self.assertIsNone(self.service.snapshot(self.service.row(job))['progress'])
        with server.connect_db() as db:
            db.execute("UPDATE vortex_jobs SET status='processing' WHERE id=?", (job,))
        for progress in (None, float('nan'), float('inf'), True, '50%'):
            self.service._event(job, {'phase': 'Resolving source', 'progress': progress})
            self.assertIsNone(self.service.snapshot(self.service.row(job))['progress'])
        self.service._event(job, {'progress': 32.25})
        self.assertEqual(self.service.snapshot(self.service.row(job))['progress'], 32.25)
        unavailable = {'ready': True, 'engines': {'yt-dlp': True, 'gallery-dl': False, 'spotdl': False}}
        with patch.object(self.service, 'capability', return_value=unavailable):
            for value in ('https://open.spotify.com/track/example',):
                response = self.submit(input=value, requestId='missing-tool')
                self.assertEqual(response.status_code, 503, response.json)
                self.assertIn('InstallVortexTools', response.json['error'])
            response = self.submit(input='https://instagram.com/p/example', requestId='alternative-tool')
            self.assertEqual(response.status_code, 202, response.json)

    def test_normalized_receipt_is_one_job_and_account_limits_still_apply(self):
        first = self.submit(input='youtu.be/abcdefghijk?t=30', requestId='same')
        again = self.submit(input='https://www.youtube.com/watch?v=abcdefghijk&t=30', requestId='same')
        self.assertEqual(first.status_code, 202)
        self.assertEqual(first.json['id'], again.json['id'])
        for i in range(2):
            self.assertEqual(self.submit(requestId='extra-' + str(i)).status_code, 202)
        self.assertEqual(self.submit(requestId='over-limit').status_code, 429)
        other = self.submit(headers=self.bob, requestId='same')
        self.assertEqual(other.status_code, 202)
        self.assertNotEqual(other.json['id'], first.json['id'])
        with server.connect_db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM vortex_jobs').fetchone()[0], 4)

    def test_inspection_receipts_expose_canonical_input_without_duplicate_jobs(self):
        # Queue/HTTP contract only: the fixture mocks DNS and never runs a provider.
        cases = (
            ('https://x.com/moviehub222/status/2104675740168155503/video/1?s=46',
             'https://x.com/moviehub222/status/2104675740168155503/video/1'),
            ('https://youtu.be/abcdefghijk?t=30',
             'https://www.youtube.com/watch?v=abcdefghijk&t=30'),
        )
        for index, (submitted, canonical) in enumerate(cases):
            with self.subTest(submitted=submitted):
                request_id = f'normalized-inspection-{index}'
                accepted = self.submit(kind='inspect', input=submitted, requestId=request_id)
                self.assertEqual(accepted.status_code, 202, accepted.json)
                job_id = accepted.json['id']
                self.assertEqual(accepted.json['input'], canonical)
                self.assertEqual(accepted.json['requestId'], request_id)
                self.assertEqual(accepted.json['kind'], 'inspect')
                polled = self.client.get('/api/vortex/jobs/' + job_id, headers=self.alice)
                self.assertEqual(polled.status_code, 200, polled.json)
                self.assertEqual(polled.json['id'], job_id)
                self.assertEqual(polled.json['input'], canonical)
                self.assertEqual(polled.json['requestId'], request_id)
                for value in (submitted, canonical):
                    repeated = self.submit(kind='inspect', input=value, requestId=request_id)
                    self.assertEqual(repeated.status_code, 202, repeated.json)
                    self.assertEqual(repeated.json['id'], job_id)
                    self.assertEqual(repeated.json['input'], canonical)
                with server.connect_db() as db:
                    self.assertEqual(db.execute(
                        'SELECT COUNT(*) FROM vortex_jobs WHERE request_id=?',
                        (request_id,)).fetchone()[0], 1)
        with server.connect_db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM vortex_jobs').fetchone()[0], len(cases))

    def test_shared_global_queue_and_storage_limits_are_not_per_engine(self):
        with patch.object(vortex, 'MAX_GLOBAL_ACTIVE', 1):
            self.accepted()
            self.assertEqual(self.submit(headers=self.bob, requestId='bob').status_code, 429)
        with patch.object(vortex, 'ACCOUNT_BYTES', vortex.MAX_BYTES):
            self.assertEqual(self.submit(requestId='quota').status_code, 507)

    def test_sanitized_diagnostics_never_become_public_job_state(self):
        job = self.accepted()
        with server.connect_db() as db:
            db.execute("UPDATE vortex_jobs SET status='processing' WHERE id=?", (job,))
        before = self.service.snapshot(self.service.row(job))
        with patch.object(server.app.logger, 'info') as log:
            self.service._event(job, {'diagnostic': {'engine': 'yt-dlp', 'category': 'timeout', 'elapsedMs': 9,
                                                    'url': 'https://example.com/?signed=secret', 'cookie': 'secret'}})
            self.assertEqual(log.call_count, 1)
            self.assertNotIn('secret', str(log.call_args))
            self.service._event(job, {'diagnostic': {'engine': 'secret', 'category': 'oops', 'elapsedMs': 1}})
            self.assertEqual(log.call_count, 1)
        self.assertEqual(before, self.service.snapshot(self.service.row(job)))


class ProcessTreeCancellationTests(unittest.TestCase):
    @staticmethod
    def descendant_is_alive(pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        state = Path('/proc') / str(pid) / 'stat'
        return state.exists() and state.read_text().split()[2] != 'Z'

    @unittest.skipUnless(os.name == 'posix' and Path('/proc').exists(), 'POSIX process-group runtime check')
    def test_cleanup_kills_descendants_after_extractor_parent_has_exited(self):
        script = ("import subprocess,sys; "
                  "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'],"
                  "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); print(child.pid,flush=True)")
        process = subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.PIPE,
                                   text=True, start_new_session=True)
        try:
            descendant = int(process.stdout.readline().strip())
            process.wait(timeout=5)
            vortex.VortexJobs.terminate(process)
            deadline = time.monotonic() + 2
            while self.descendant_is_alive(descendant) and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertFalse(self.descendant_is_alive(descendant), 'Orphaned extractor child remains alive')
        finally:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.stdout.close()

    @unittest.skipUnless(os.name == 'posix' and Path('/proc').exists(), 'POSIX process-group runtime check')
    def test_termination_kills_extractor_and_its_descendant(self):
        script = ("import subprocess,sys,time; "
                  "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
                  "print(child.pid,flush=True); time.sleep(30)")
        process = subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.PIPE,
                                   text=True, start_new_session=True)
        try:
            descendant = int(process.stdout.readline().strip())
            vortex.VortexJobs.terminate(process)
            self.assertIsNotNone(process.poll())
            deadline = time.monotonic() + 2
            alive = True
            while time.monotonic() < deadline:
                try:
                    os.kill(descendant, 0)
                except ProcessLookupError:
                    alive = False
                    break
                state = Path('/proc') / str(descendant) / 'stat'
                if not state.exists() or state.read_text().split()[2] == 'Z':
                    alive = False
                    break
                time.sleep(0.01)
            self.assertFalse(alive, 'Extractor descendant survived cancellation')
        finally:
            vortex.VortexJobs.terminate(process)
            process.stdout.close()


if __name__ == '__main__':
    unittest.main()

