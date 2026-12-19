"""One Vortex account and provider per dedicated, interactive PC browser.

The service never opens a user browser as SYSTEM. Pairing and link delivery
are limited to a local helper. The queue stores only the post and binding ID.
"""
import hashlib
import re
import secrets
import threading
import time

from flask import g, jsonify, request
from vortex_meta import PROVIDERS, media_url, meta_post


class ProfileError(Exception):
    """Only human-readable, authored messages can cross the job boundary."""


def digest(value):
    return hashlib.sha256(value.encode('ascii')).hexdigest()


class BrowserProfiles:
    def __init__(self, jobs):
        self.jobs = jobs
        self.lock = threading.Lock()
        self.work = {}
        self.pairing = {}

    def initialize(self, db):
        with self.lock:
            self.pairing.clear()
            self.work.clear()
        db.execute('''CREATE TABLE IF NOT EXISTS vortex_profiles (
            uid TEXT NOT NULL, provider TEXT NOT NULL, binding TEXT UNIQUE NOT NULL,
            secret_hash TEXT UNIQUE NOT NULL, PRIMARY KEY(uid, provider))''')

    def binding(self, uid, provider):
        with self.jobs.db() as db:
            row = db.execute('SELECT binding FROM vortex_profiles WHERE uid=? AND provider=?',
                             (uid, provider)).fetchone()
        return row[0] if row else None

    def routes(self):
        app, error = self.jobs.app, self.jobs.Error

        @app.route('/api/vortex/profiles', methods=['GET', 'POST', 'DELETE'])
        def vortex_profiles():
            uid = self.jobs._uid()
            if request.method == 'GET':
                with self.jobs.db() as db:
                    rows = db.execute('SELECT provider FROM vortex_profiles WHERE uid=?', (uid,)).fetchall()
                return jsonify(linked=[r[0] for r in rows])
            data = request.get_json(silent=True)
            if not isinstance(data, dict) or set(data) != {'provider'} or data['provider'] not in PROVIDERS:
                raise error('Choose Facebook or Instagram.')
            provider = data['provider']
            with self.lock:
                now = time.monotonic()
                self.pairing = {key: item for key, item in self.pairing.items()
                                if item[2] > now and item[:2] != (uid, provider)}
                if request.method == 'DELETE':
                    with self.jobs.db() as db:
                        db.execute('DELETE FROM vortex_profiles WHERE uid=? AND provider=?', (uid, provider))
                    return jsonify(disconnected=True)
                # Never expose a saved session, token, or another account's pairing details.
                code = secrets.token_urlsafe(18)
                email = getattr(g, 'identity_claims', {}).get('email') or uid
                self.pairing[digest(code)] = (uid, provider, now + 600, email)
                response = jsonify(code=code, expiresIn=600)
                response.headers['Cache-Control'] = 'no-store'
                return response

        @app.post('/api/vortex/profile-agent')
        def vortex_profile_agent():
            # No browser clients, public reverse proxy or remote peers.
            if (request.remote_addr not in ('127.0.0.1', '::1')
                    or request.host.split(':')[0] != '127.0.0.1'
                    or any(k.lower() in ('origin', 'forwarded', 'referer', 'via') or
                           k.lower().startswith(('x-forwarded-', 'sec-fetch-', 'tailscale-')) for k in request.headers.keys())
                    or not request.is_json or not 0 < (request.content_length or 0) <= 16384):
                raise error('Local browser connection required.', 403)
            data = request.get_json(silent=True)
            with self.lock:
                result = self.agent(data if isinstance(data, dict) else {})
            response = jsonify(result)
            response.headers['Cache-Control'] = 'no-store'
            return response

    def agent(self, data):
        op, token = data.get('op'), data.get('token')
        denied = self.jobs.Error('This browser connection is unavailable.', 403)
        if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{24,80}', token):
            raise denied
        key = digest(token)
        if op in ('check', 'connect'):
            pending = self.pairing.get(key)
            if not pending or time.monotonic() >= pending[2]:
                raise denied
            uid, provider, _, account = pending
            if self.jobs.app.config['PROFILE_BLOCKED'](uid):
                raise denied
            if op == 'check':
                return {'provider': provider, 'account': account}
            # Rotate both values on re-pair. Old jobs cannot switch profiles.
            secret = secrets.token_urlsafe(32)
            with self.jobs.db() as db:
                db.execute('INSERT OR REPLACE INTO vortex_profiles VALUES (?,?,?,?)',
                           (uid, provider, secrets.token_hex(16), digest(secret)))
            self.pairing.pop(key)
            return {'secret': secret}
        with self.jobs.db() as db:
            row = db.execute('SELECT uid,provider,binding FROM vortex_profiles WHERE secret_hash=?', (key,)).fetchone()
        if not row or self.jobs.app.config['PROFILE_BLOCKED'](row[0]):
            raise denied
        uid, provider, binding = row
        if op == 'disconnect':
            with self.jobs.db() as db:
                db.execute('DELETE FROM vortex_profiles WHERE secret_hash=?', (key,))
            return {'disconnected': True}
        job = self.work.get(binding)
        if op == 'poll':
            if not job or job['claimed']:
                return {}
            job['claimed'] = True
            return {'task': job['task'], 'post': job['post'], 'provider': provider}
        if op != 'result' or not job or not job['claimed'] or data.get('task') != job['task'] or job['done'].is_set():
            raise self.jobs.Error('Browser request has ended.', 409)
        job['url'] = media_url(data.get('url'))
        job['login'] = data.get('error') == 'login'
        job['done'].set()
        return {}

    def resolve(self, row):
        binding = row['engine'].removeprefix('profile:')
        post = meta_post(row['input'])
        disconnected = 'The saved browser was disconnected. Reconnect it in your Vortex account.'
        if not post or self.binding(row['uid'], post[0]) != binding:
            raise ProfileError(disconnected)
        job = dict(task=secrets.token_urlsafe(18), post=post[1], claimed=False, done=threading.Event())
        with self.lock:
            self.work[binding] = job
        try:
            start = time.monotonic()
            while True:
                complete = job['done'].wait(.5)
                with self.jobs.db() as db:
                    active = db.execute("""SELECT 1 FROM vortex_jobs j JOIN vortex_profiles p ON p.uid=j.uid
                        WHERE j.id=? AND j.uid=? AND p.binding=? AND j.status='processing'
                        AND j.cancel_requested=0 AND j.delete_requested=0""",
                        (row['id'], row['uid'], binding)).fetchone()
                if not active or self.jobs.stop.is_set() or self.jobs.app.config['PROFILE_BLOCKED'](row['uid']):
                    raise ProfileError(disconnected)
                if complete:
                    if job['login']:
                        raise ProfileError('Sign in again on the server PC. Reconnect the browser in your Vortex account.')
                    if not job['url']:
                        raise ProfileError('The saved browser could not identify one complete, unrestricted video in this post.')
                    return job['url']
                if time.monotonic() - start > (60 if job['claimed'] else 10):
                    raise ProfileError('The saved browser did not respond. Start Vortex Browser on the server PC and retry.')
        finally:
            with self.lock:
                self.work.pop(binding, None)
