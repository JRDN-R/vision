"""Account approval and opt-in Venture alerts over the existing APNs transport.

The decision journal and the run itself are the outboxes. Local download completion
is emitted on the phone after verification, never from a server-ready job.
"""
import hashlib
import json
import re
import threading
import time
from flask import jsonify, request
from ios_live_activities import HEX_TOKEN

RUN_MESSAGES = {
    'completed': 'Your request is complete. Open Venture to see the result.',
    'error': 'Your request failed. Open Venture to check for saved work.',
    'incomplete': 'Your request ended early. Open Venture to review your progress.',
    'cancelled': 'Your request stopped. Open Venture to check for saved work.',
}
ALERT_WINDOW = 30 * 60


def destination(rid, installation):
    # Token renewal keeps the same installation. A later new installation does
    # not inherit an earlier request's opt-in. Never store raw device IDs on runs.
    return hashlib.sha256((rid + '/' + installation).encode()).hexdigest()


class IOSNotifications:
    def __init__(self, app, db, Error, transport):
        self.app, self.db, self.Error, self.transport = app, db, Error, transport
        self.stop = threading.Event()
        self.lock = threading.Lock()
        self.thread = None
        app.add_url_rule('/api/ios/notification-device', 'ios_notification_device', self.device, methods=['PUT','DELETE'])
        app.add_url_rule('/api/venture/conversations/<cid>/runs/<rid>/alerts',
                         'venture_run_alerts', self.alerts, methods=['GET', 'PUT'])

    def initialize(self):
        self.close()
        self.stop.clear()
        with self.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS ios_notification_devices (
                token_hash TEXT PRIMARY KEY, uid TEXT NOT NULL, installation TEXT NOT NULL,
                token_cipher BLOB NOT NULL, last_decision INTEGER NOT NULL,
                expires REAL NOT NULL, next_attempt REAL NOT NULL DEFAULT 0,
                failures INTEGER NOT NULL DEFAULT 0)''')
            columns = {row[1] for row in db.execute('PRAGMA table_info(project_runs)')}
            if 'venture_alerts_json' not in columns:
                db.execute('ALTER TABLE project_runs ADD COLUMN venture_alerts_json TEXT')
            if 'venture_alerts_due' not in columns:
                db.execute('ALTER TABLE project_runs ADD COLUMN venture_alerts_due REAL NOT NULL DEFAULT 0')
            db.execute('''CREATE INDEX IF NOT EXISTS venture_pending_alerts ON project_runs(venture_alerts_due)
                          WHERE venture_alerts_json IS NOT NULL''')

    def alerts(self, cid, rid):
        uid = self.transport._authorize()
        change = request.method == 'PUT'
        if change:
            self.transport._limit(uid)
            request.max_content_length = 1024
            body = request.get_json(silent=True)
            if not isinstance(body, dict) or set(body) != {'enabled'} or type(body['enabled']) is not bool:
                raise self.Error('Choose whether to receive this alert.', 400)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE' if change else 'BEGIN')
            run = db.execute('''SELECT r.status, r.venture_alerts_json FROM project_runs r
                JOIN venture_conversations c ON c.id=r.project_id
                JOIN projects p ON p.id=c.id AND p.owner_uid=c.uid
                WHERE c.uid=? AND c.deleted_at IS NULL AND c.id=? AND r.id=?''', (uid, cid, rid)).fetchone()
            if not run:
                raise self.Error('This request is unavailable.', 404)
            devices = {destination(rid, row[0]) for row in db.execute(
                'SELECT installation FROM ios_notification_devices WHERE uid=? AND expires>?', (uid, time.time()))}
            reason = ('finished' if run['status'] in RUN_MESSAGES else
                      'unavailable' if not self.transport.ready else
                      'unregistered' if not devices else None)
            pending = json.loads(run['venture_alerts_json'] or '{}')
            if change and (not body['enabled'] or not reason):
                pending = dict.fromkeys(devices, 0) if body['enabled'] else {}
                db.execute('UPDATE project_runs SET venture_alerts_json=?,venture_alerts_due=0 WHERE id=?',
                           (json.dumps(pending) if pending else None, rid))
        return jsonify(available=not reason, enabled=not reason and bool(devices.intersection(pending)),
                       devices=len(devices), reason=reason)

    def _post_alert(self, device, payload, collapse, now, expires):
        t = self.transport
        token = t.decrypt(device['token_cipher'])
        if not HEX_TOKEN.fullmatch(token):
            raise ValueError('Invalid protected token')
        base = 'https://api.sandbox.push.apple.com' if t.settings['environment']=='sandbox' else 'https://api.push.apple.com'
        headers = {'authorization':'bearer '+t._provider(now),'apns-topic':t.settings['bundleId'],
                   'apns-push-type':'alert','apns-priority':'10','apns-expiration':str(int(expires)),
                   'apns-collapse-id':collapse,'content-type':'application/json'}
        response = t.client.post(base+'/3/device/'+token, json=payload, headers=headers)
        code = response.status_code
        response.close()
        if code in (400, 404, 410):
            with self.db() as db:
                db.execute('DELETE FROM ios_notification_devices WHERE token_hash=? AND uid=?',
                           (device['token_hash'], device['uid']))
        return code

    def _run_alerts(self, now):
        # No names, file paths, error messages, prompts or answers in a push.
        t = self.transport
        sent = 0
        with self.db() as db:
            rows = [dict(r) for r in db.execute('''SELECT r.id,r.status,r.updated_at,r.venture_alerts_json,c.uid
                FROM project_runs r JOIN venture_conversations c ON c.id=r.project_id
                JOIN projects p ON p.id=c.id AND p.owner_uid=c.uid
                WHERE r.venture_alerts_json IS NOT NULL AND c.deleted_at IS NULL AND r.venture_alerts_due<=?
                AND r.status IN ('completed','error','cancelled','incomplete')
                ORDER BY r.venture_alerts_due,r.updated_at LIMIT 50''', (now,))]
        for row in rows:
            if self.stop.is_set():
                break
            uid, rid = row['uid'], row['id']
            expires = row['updated_at'] + ALERT_WINDOW
            pending = json.loads(row['venture_alerts_json'])
            if expires <= now or t.accounts.blocked(uid):
                pending.clear()
            payload = {'aps': {'alert': {'title': 'Venture', 'body': RUN_MESSAGES[row['status']]},
                               'sound': 'default'}, 'kind': 'venture', 'uid': uid.removeprefix('firebase:')}
            for key, attempts in list(pending.items()):
                if self.stop.is_set():
                    return sent
                if attempts < 0:
                    # Prior process may have dispatched before it exited.
                    del pending[key]
                    continue
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    devices = db.execute('''SELECT * FROM ios_notification_devices
                        WHERE uid=? AND expires>?''', (uid, time.time()))
                    device = next((d for d in devices if destination(rid, d['installation']) == key), None)
                    if not device:
                        del pending[key]
                        continue
                    # Claim this installation before I/O. Recheck ownership, opt-in,
                    # and deletion. Never replay an ambiguous push after restart.
                    pending[key] = -1
                    claimed = json.dumps(pending)
                    if not db.execute('''UPDATE project_runs SET venture_alerts_json=?
                        WHERE id=? AND venture_alerts_json=? AND status=? AND project_id IN
                        (SELECT c.id FROM venture_conversations c JOIN projects p ON p.id=c.id AND p.owner_uid=c.uid
                         WHERE c.uid=? AND c.deleted_at IS NULL)''',
                        (claimed, rid, row['venture_alerts_json'], row['status'], uid)).rowcount:
                        break
                    row['venture_alerts_json'] = claimed
                del pending[key]
                try:
                    code = self._post_alert(device, payload, key, now, expires)
                    if code == 200:
                        sent += 1
                    elif code == 429 or code >= 500:
                        pending[key] = attempts + 1
                except Exception:
                    self.app.logger.warning('Venture notification delivery could not be confirmed.')
            due = now + min(300, 15 * 2**min(max(pending.values(), default=0), 5)) if pending else 0
            with self.db() as db:
                db.execute('''UPDATE project_runs SET venture_alerts_json=?,venture_alerts_due=?
                    WHERE id=? AND venture_alerts_json=?''',
                    (json.dumps(pending) if pending else None, due, rid, row['venture_alerts_json']))
        return sent

    def device(self):
        uid = self.transport._authorize()
        self.transport._limit(uid)
        request.max_content_length = 4096
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or set(body) != {'token','installation'}:
            raise self.Error('Invalid notification registration.', 400)
        token, installation = body['token'], body['installation']
        if not isinstance(token,str) or not HEX_TOKEN.fullmatch(token) or not isinstance(installation,str) or not re.fullmatch(r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}',installation):
            raise self.Error('Invalid notification registration.', 400)
        token = token.lower()
        digest = hashlib.sha256(token.encode()).hexdigest()
        if request.method == 'DELETE':
            with self.db() as db:
                db.execute('DELETE FROM ios_notification_devices WHERE token_hash=? AND installation=? AND uid=?',(digest,installation,uid))
            return jsonify(removed=True)
        if not self.transport.ready:
            raise self.Error('Apple push is not configured. In-app approval checks still work.',503)
        cipher = self.transport.encrypt(token)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT * FROM ios_notification_devices WHERE token_hash=?',(digest,)).fetchone()
            if old and old['installation'] != installation and old['uid'] != uid:
                raise self.Error('Device registration does not match this installation.',409)
            if old is None:
                old = db.execute('SELECT * FROM ios_notification_devices WHERE installation=?',(installation,)).fetchone()
            count = db.execute('SELECT COUNT(*) FROM ios_notification_devices WHERE uid=? AND installation!=? AND expires>?',(uid,installation,time.time())).fetchone()[0]
            if count >= 20:
                raise self.Error('This account has too many notification devices.',429)
            last = old['last_decision'] if old and old['uid']==uid else db.execute('SELECT COALESCE(MAX(id),0) FROM gemini_access_decisions WHERE uid=?',(uid,)).fetchone()[0]
            db.execute('DELETE FROM ios_notification_devices WHERE installation=? AND token_hash!=?',(installation,digest))
            db.execute('INSERT OR REPLACE INTO ios_notification_devices(token_hash,uid,installation,token_cipher,last_decision,expires) VALUES(?,?,?,?,?,?)',(digest,uid,installation,cipher,last,time.time()+90*86400))
        return jsonify(registered=True)

    def process_once(self):
        t = self.transport
        if not t.ready or not self.lock.acquire(blocking=False): return 0
        sent = 0
        try:
            now = time.time()
            with self.db() as db:
                db.execute('DELETE FROM ios_notification_devices WHERE expires<=?',(now,))
                # Only devices with new decisions enter the batch; idle devices
                # cannot starve later registrations indefinitely.
                rows = [dict(r) for r in db.execute('''SELECT d.* FROM ios_notification_devices d
                    WHERE next_attempt<=? AND EXISTS (SELECT 1 FROM gemini_access_decisions a
                    WHERE a.uid=d.uid AND a.id>d.last_decision)
                    ORDER BY next_attempt,token_hash LIMIT 100''',(now,))]
            for row in rows:
                if self.stop.is_set(): break
                uid, digest = row['uid'], row['token_hash']
                if t.accounts.blocked(uid):
                    with self.db() as db: db.execute('DELETE FROM ios_notification_devices WHERE token_hash=? AND uid=?',(digest,uid))
                    continue
                with self.db() as db:
                    decision = db.execute('SELECT id,status FROM gemini_access_decisions WHERE uid=? AND id>? ORDER BY id DESC LIMIT 1',(uid,row['last_decision'])).fetchone()
                if not decision: continue
                delivered = decision['status'] != 'approved'
                try:
                    if not delivered:
                        payload = {'aps':{'alert':{'title':'Account upgrade approved','body':'Your account now has access to Gemini and Luna.'},'sound':'default'},'kind':'upgrade','uid':uid.removeprefix('firebase:'),'decisionID':decision['id']}
                        code = self._post_alert(row, payload, 'account-upgrade', now, int(now)+300)
                        if code in (400,404,410):
                            continue
                        if code!=200: raise ValueError('Push deferred')
                        delivered=True;sent+=1
                    if delivered:
                        with self.db() as db: db.execute('UPDATE ios_notification_devices SET last_decision=?,failures=0,next_attempt=0 WHERE token_hash=? AND uid=?',(decision['id'],digest,uid))
                except Exception:
                    # Never expose the device token, key JWT, or transport exception.
                    failures=row['failures']+1
                    with self.db() as db: db.execute('UPDATE ios_notification_devices SET failures=?,next_attempt=? WHERE token_hash=? AND uid=?',(failures,now+min(3600,15*2**min(failures,8)),digest,uid))
            return sent + self._run_alerts(now)
        finally: self.lock.release()

    def start(self):
        if self.thread and self.thread.is_alive(): return
        self.stop.clear()
        def run():
            while not self.stop.is_set():
                try: self.process_once()
                except Exception: self.app.logger.warning('An account notification was deferred.')
                self.stop.wait(10)
        self.thread=threading.Thread(target=run,name='vision-account-notifications',daemon=True);self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread: self.thread.join(timeout=15)
        self.thread=None
