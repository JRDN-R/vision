"""Venture's online checkpoints. A file check never creates a model response."""
from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
import json
import mimetypes
import os
from datetime import datetime, timezone
from pathlib import Path
import secrets
import shutil
import tempfile
import threading
import time

import requests

from owned_assets import reject_link
from venture_output import save_outputs

INTERVAL = 60
RETRIES = (10, 30, 60, 120, 240, 300)
VENTURE_BYTES = 20 * 1024**3
RESERVE = 1024**3
TOOL_NAMES = {'code_interpreter_call': 'code', 'web_search_call': 'web',
              'function_call': 'files', 'file_search_call': 'files'}
TOOL_LABELS = {'code': 'Running code', 'web': 'Searching the web', 'files': 'Reading files'}
STATUS = {'queued': 'Waiting for the PC', 'preparing': 'Preparing inputs',
          'submitting': 'Contacting OpenAI', 'in_progress': 'Working',
          'saving': 'Checking for final files', 'completed': 'Completed',
          'error': 'Run failed', 'cancelled': 'Stopped', 'incomplete': 'Stopped before finishing'}


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat() if value else None


def public(row, files):
    state = json.loads(row.get('checkpoint_json') or '{}')
    if not state:
        return None
    ready = [f for f in files if f['path']]
    return dict(lastContactAt=iso(state.get('contact')), lastCheckedAt=iso(state.get('checked')),
                lastSavedAt=iso(state.get('saved')), savedFiles=len(ready),
                savedBytes=sum(f['size'] for f in ready), textChars=len(row['text']),
                warning=state.get('warning'), events=state['events'], activity=state['activity'],
                persistent=state['persistent'], backups=state['backups'], summary=state.get('summary'),
                tools=state['tools'])


def advance(row, fields, change):
    """Merge updates while holding the run transaction. No raw tool inputs or reasoning."""
    now = fields['updated_at']
    state = json.loads(row['checkpoint_json'] or '{}')
    if not state:
        opts = json.loads(row['run_options_json'] or '{}')
        state = dict(events=[], tools=dict(code=0, web=0, files=0), activity='',
                     backups=opts.get('codeInterpreter', True), persistent=opts.get('mode') == 'persistent')
    def event(label):
        if not state['events'] or state['events'][-1]['label'] != label:
            state['events'] = [*state['events'][-11:], dict(at=iso(now), label=label)]
    status = fields.get('status', row['status'])
    if not state['events'] or row['status'] != status:
        state['activity'] = STATUS.get(status, 'Working')
        event(state['activity'])
    if change.get('contact'):
        state['contact'] = now
    if change.get('opening'):
        state['opening'] = True
    if change.get('workspace'):
        state.pop('opening', None)
        state['workspaceAt'] = now
        event('File workspace connected')
    if change.get('summary'):
        state['summary'] = change['summary'][:2000]
    if change.get('tools'):
        # A polling response includes earlier calls too. Count each opaque ID once.
        seen = state.get('seen', [])
        for tool, token in change['tools']:
            tag = hashlib.sha256(token.encode()).hexdigest()[:24]
            if tag not in seen:
                seen.append(tag)
                state['tools'][tool] += 1
                event(TOOL_LABELS[tool] + ' · ' + str(state['tools'][tool]))
        state['seen'] = seen[-2048:]
    if status == 'in_progress':
        if change.get('activity'):
            state['activity'] = change['activity']
        elif fields.get('phase') in ('Searching the web', 'Writing response', 'Running code',
                                     'Working with files', 'Reconnecting to OpenAI', 'Stopping'):
            if state['activity'] != fields['phase']:
                state['activity'] = fields['phase']
                event(state['activity'])
    if 'text' in fields:
        # Preserve the last public draft even when a tool round or a failure
        # replaces the provider response with an empty output.
        if fields['text'] and fields['text'] != row['text']:
            state['saved'] = now
            if not row['text']:
                event('Answer text saved')
        elif not fields['text'] and row['text']:
            state['partialText'] = row['text']
    if status in ('error', 'incomplete', 'cancelled') and not fields.get('text', row['text']):
        fields['text'] = state.get('partialText', '')
    if 'warning' in change:
        if change['warning'] and not state.get('warning'):
            event('Backup needs attention')
        state['warning'] = change['warning']
    if change.get('checked'):
        state['checked'] = now
    if change.get('attempt'):
        state['attempt'] = now
    if change.get('count'):
        state['saved'] = now
        event('Backed up ' + str(change['count']) + (' file' if change['count'] == 1 else ' files'))
    if 'retries' in change:
        state['retries'] = change['retries']
        if change['retries']:
            state['activity'] = 'Retrying file backup'
            event('Retrying file backup')
    if status in ('completed', 'error', 'cancelled', 'incomplete'):
        state.pop('seen', None)
        state.pop('partialText', None)
    fields['checkpoint_json'] = json.dumps(state, separators=(',', ':'))


def observation(row, response):
    tools = []
    info = dict(contact=True, activity='Waiting for OpenAI' if response.get('status') == 'queued' else 'Working')
    summary = []
    for i, item in enumerate(response.get('output') or []):
        kind = item.get('type')
        if kind in TOOL_NAMES:
            name = TOOL_NAMES[kind]
            token = item.get('id') or item.get('call_id') or f"{response.get('id')}/{i}/{kind}"
            tools.append((name, str(token)))
            if item.get('status') in ('in_progress', 'searching', 'interpreting'):
                info['activity'] = TOOL_LABELS[name]
        elif kind == 'reasoning':
            summary.extend(s['text'] for s in item.get('summary') or []
                           if s.get('type') == 'summary_text' and isinstance(s.get('text'), str))
        elif kind == 'message' and item.get('status') == 'in_progress':
            info['activity'] = 'Writing response'
    if summary and json.loads(row.get('run_options_json') or '{}').get('summary') != 'off':
        info['summary'] = '\n'.join(summary)
    info['tools'] = tools
    return info


class Checkpoints:
    def __init__(self, sessions):
        self.s = sessions
        # Serialize a last sweep with any backup already underway, never with
        # regular polling for other runs. No DB lock while awaiting HTTP.
        self.locks = [threading.RLock() for _ in range(64)]

    def lock(self, rid):
        return self.locks[hash(rid) % len(self.locks)]

    def initialize(self, db):
        for table, values in [('project_runs', [('checkpoint_json', 'TEXT')]),
                              ('run_artifacts', [('backup_at', 'REAL'), ('backup_sha256', 'TEXT')])]:
            columns = {r[1] for r in db.execute('PRAGMA table_info(' + table + ')')}
            for name, typ in values:
                if name not in columns:
                    db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {typ}')

    def workspace(self, row, key, uploaded):
        """Bind the workspace BEFORE the paid response can start or fail."""
        from sessions import ID, UpstreamFailure
        rid = row['id']
        run = self.s.row(rid)
        if json.loads(run.get('checkpoint_json') or '{}').get('opening'):
            raise UpstreamFailure('Workspace creation could not be confirmed. No model request was sent.', 409)
        previous = run.get('container_id')
        if previous:
            # Restart during preparation. Never silently bill for a second workspace.
            existing = self.s.call_json(key, 'GET', '/containers/' + previous)
            if existing.get('status') in ('active', 'running'):
                return previous
            raise UpstreamFailure('The file workspace expired before submission. Review the saved inputs and try again.', 410)
        name = 'Venture-' + hashlib.sha256(rid.encode()).hexdigest()[:24]
        spec = dict(name=name, memory_limit='1g')
        if uploaded:
            spec['file_ids'] = uploaded
        # Mark the request before sending it. An ambiguous POST must not be
        # repeated by the preparation retry loop after an outage or restart.
        self.s.update(rid, phase='Opening file workspace', checkpoint_change={'opening': True})
        result = self.s.call_json(key, 'POST', '/containers', json=spec, timeout=(15, 120))
        cid = result.get('id')
        if not isinstance(cid, str) or not ID.fullmatch(cid):
            raise UpstreamFailure('OpenAI did not confirm a file workspace. The model was not started.', 400)
        self.s.update(rid, container_id=cid, checkpoint_change={'workspace': True, 'contact': True})
        return cid

    def monitor_once(self, submit=None):
        with self.s.db() as db:
            rows = db.execute("""SELECT r.id,r.checkpoint_json FROM project_runs r JOIN venture_conversations c
                ON c.id=r.project_id AND c.deleted_at IS NULL
                WHERE r.status IN ('submitting','in_progress') AND r.container_id IS NOT NULL
                AND r.key_cipher IS NOT NULL AND r.provider='openai' ORDER BY r.updated_at""").fetchall()
        for record in rows:
            if self.s.stop.is_set():
                return
            state = json.loads(record['checkpoint_json'] or '{}')
            if state.get('backups') and time.time()-state.get('attempt', 0) >= INTERVAL:
                (submit or self.check_live)(record['id'])

    def check_live(self, rid):
        from sessions import unprotect_secret
        try:
            with self.lock(rid):
                row = self.s.row(rid)
                if (row['status'] not in ('submitting','in_progress') or not row['key_cipher']
                        or row['cancel_requested'] or self.s.stop.is_set()):
                    return
                self.collect(row, unprotect_secret(row['key_cipher']), {}, final=False)
        except Exception:
            self.s.app.logger.warning('Venture could not run a live file check. It will check again.')

    def loop(self):
        # Avoid a long download in one chat blocking all other backup checks.
        pending = {}
        with ThreadPoolExecutor(max_workers=4,thread_name_prefix='venture-files') as pool:
            def schedule(rid):
                if rid not in pending:
                    pending[rid] = pool.submit(self.check_live, rid)
            while not self.s.stop.wait(5):
                pending = {rid:f for rid,f in pending.items() if not f.done()}
                try:
                    self.monitor_once(schedule)
                except Exception:
                    self.s.app.logger.warning('Venture backup monitor will reconnect.')

    def collect(self, row, key, response, final=True):
        """Best effort. Keep all good files, even when another file fails."""
        rid = row['id']
        with self.lock(rid):
            try:
                return self._collect(row, key, response, final)
            except Exception:
                self.s.app.logger.warning('A Venture file check could not finish.')
                self.s.update(rid, checkpoint_change=dict(attempt=True, warning=
                    'The PC could not finish checking files. Previously saved downloads are still available.'))
                return True

    def _collect(self, row, key, response, final):
        from sessions import ID, UpstreamFailure, safe_name
        rid, cid = row['id'], row['container_id']
        candidates, cited = {}, set()
        for item in response.get('output') or []:
            for content in item.get('content') or []:
                for annotation in content.get('annotations') or []:
                    if annotation.get('type') != 'container_file_citation':
                        continue
                    c, f = annotation.get('container_id'), annotation.get('file_id')
                    if all(isinstance(v,str) and ID.fullmatch(v) for v in (c, f)):
                        candidates[c, f] = (safe_name(annotation.get('filename') or f), None)
                        cited.add((c, f))
        if not cid and not cited:
            return False
        retry, checked, saved, warning = False, False, 0, None
        if cid:
            try:
                params = {'limit': 100}
                cursors = set()
                while True:
                    page = self.s.call_json(key, 'GET', '/containers/'+cid+'/files', params=params, timeout=(8, 30))
                    if not isinstance(page.get('data'), list):
                        raise UpstreamFailure('Incomplete file list.')
                    for file in page['data']:
                        fid = file.get('id')
                        if (not isinstance(fid, str) or not ID.fullmatch(fid)
                                or file.get('container_id', cid) != cid or file.get('source') != 'assistant'):
                            continue
                        name = candidates.get((cid,fid), (None,None))[0]
                        size = file.get('bytes')
                        candidates[cid,fid] = (name or safe_name(file.get('path') or file.get('filename') or fid),
                                                size if type(size) is int and size >= 0 else None)
                    if not page.get('has_more'):
                        checked = True
                        break
                    last = page.get('last_id')
                    if not isinstance(last,str) or not ID.fullmatch(last) or last in cursors:
                        raise UpstreamFailure('Incomplete file list.')
                    cursors.add(last)
                    params = {'limit': 100, 'after': last}
            except UpstreamFailure as exc:
                retry = transient(exc)
                warning = ('OpenAI’s file workspace is unavailable. Only previously saved or linked files may be available.'
                           if not retry else 'Could not finish checking the file workspace.')
        if final:
            # A prior sweep may have registered a file just before a transfer
            # failed. Its ID is still useful if the final listing is incomplete.
            with self.s.db() as db:
                for f in db.execute('SELECT * FROM run_artifacts WHERE run_id=? AND path IS NULL',(rid,)):
                    candidates.setdefault((f['container_id'],f['file_id']), (f['name'],None))
        names = {candidates[pair][0] for pair in cited}
        # Register/download independently: one bad file must never block the rest.
        for (container, fid), (name, size) in candidates.items():
            try:
                saved += self.download(row, key, container, fid, name, size, cited, names, final)
            except (UpstreamFailure, OSError, ValueError, requests.RequestException) as exc:
                retry |= transient(exc)
                warning = 'Some files could not be backed up. Check the file list for details.'
                message = ('The PC could not save this file. Check disk space.' if isinstance(exc, OSError)
                           else 'OpenAI could not supply the complete file.')
                if isinstance(exc, UpstreamFailure) and exc.status == 413:
                    message = 'This file exceeds the PC backup limit.'
                with self.s.db() as db:
                    db.execute('UPDATE run_artifacts SET error=? WHERE run_id=? AND container_id=? AND file_id=?',
                               (message, rid, container, fid))
        save_outputs(self.s.venture, row, cited)
        with self.s.db() as db:
            problem = db.execute("SELECT 1 FROM run_artifacts WHERE run_id=? AND (pc_folder='' OR error IS NOT NULL)",(rid,)).fetchone()
        if problem and not warning:
            warning = 'One or more copies need attention. Check the file list.'
        self.s.update(rid, checkpoint_change=dict(attempt=True, checked=checked, count=saved, warning=warning))
        return retry

    def download(self, row, key, cid, fid, name, expected, cited, names, final):
        from sessions import ARTIFACT_LIMIT, UpstreamFailure
        rid = row['id']
        with self.s.db() as db:
            old = db.execute('SELECT * FROM run_artifacts WHERE run_id=? AND container_id=? AND file_id=?',
                             (rid,cid,fid)).fetchone()
            # New IDs are immutable snapshots. If the provider overwrites an ID,
            # refresh changed sizes live and verify the final version once.
            if old and old['path'] and Path(old['path']).is_file():
                if expected in (None,old['size']) and not (final and row['status']=='saving'):
                    return 0
            aid = old['id'] if old else secrets.token_hex(16)
            mime = mimetypes.guess_type(name)[0] or 'application/octet-stream'
            cached = db.execute('''SELECT a.path,a.size,a.backup_sha256 FROM run_artifacts a
                JOIN project_runs r ON r.id=a.run_id WHERE r.project_id=? AND a.run_id<>?
                AND a.container_id=? AND a.file_id=? AND a.path IS NOT NULL LIMIT 1''',
                (row['project_id'], rid, cid, fid)).fetchone()
            reusable = cached and Path(cached['path']).is_file() and expected in (None,cached['size'])
            if reusable and not old and (cid,fid) not in cited and (name in names or not final):
                return 0
            db.execute('INSERT OR IGNORE INTO run_artifacts(id,run_id,container_id,file_id,name,mime) VALUES(?,?,?,?,?,?)',
                       (aid,rid,cid,fid,name,mime))
            if reusable and not old:
                db.execute('UPDATE run_artifacts SET path=?,size=?,backup_at=?,backup_sha256=? WHERE id=?',
                           (cached['path'],cached['size'],time.time(),cached['backup_sha256'],aid))
                return 0
        limit = VENTURE_BYTES if row.get('checkpoint_json') else ARTIFACT_LIMIT
        if expected is not None and expected > limit:
            raise UpstreamFailure('File too large.',413)
        path = self.s.venture.artifact_path(row, aid, old['name'] if old else name)
        for part in [path, *path.parents]:
            reject_link(part)
        path.parent.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(path.parent).free < RESERVE + (expected or 0):
            raise OSError('Low storage.')
        staging = tempfile.NamedTemporaryFile(dir=path.parent, suffix='.part', delete=False)
        temporary = Path(staging.name)
        try:
            size, digest = 0, hashlib.sha256()
            with staging as out:
                source = self.s.call(key, 'GET', f'/containers/{cid}/files/{fid}/content',
                                     stream=True, allow_redirects=False, timeout=(10, 90))
                try:
                    if source.status_code != 200:
                        raise UpstreamFailure('Unexpected download status.')
                    length = source.headers.get('Content-Length') if not source.headers.get('Content-Encoding') else None
                    for chunk in source.iter_content(1024*1024):
                        if self.s.stop.is_set():
                            raise UpstreamFailure('Transfer paused during shutdown.')
                        if not chunk:
                            continue
                        if size+len(chunk) > limit:
                            raise UpstreamFailure('File too large.',413)
                        if (size//(32*1024**2) != (size+len(chunk))//(32*1024**2)
                                and shutil.disk_usage(path.parent).free < RESERVE+len(chunk)):
                            raise OSError('Low storage.')
                        out.write(chunk)
                        digest.update(chunk)
                        size += len(chunk)
                    if (expected is not None and size != expected) or (length and size != int(length)):
                        raise UpstreamFailure('Incomplete file.')
                    out.flush()
                    os.fsync(out.fileno())
                finally:
                    source.close()
            if old and old['backup_sha256'] == digest.hexdigest() and old['path'] and Path(old['path']).is_file():
                with self.s.db() as db:
                    db.execute('UPDATE run_artifacts SET error=NULL WHERE id=?',(aid,))
                return 0
            os.replace(temporary, path)
            with self.s.db() as db:
                db.execute('''UPDATE run_artifacts SET path=?,size=?,error=NULL,pc_folder=NULL,backup_at=?,
                              backup_sha256=? WHERE id=?''',(str(path), size, time.time(), digest.hexdigest(), aid))
            return 1
        finally:
            temporary.unlink(missing_ok=True)


def transient(exc):
    from sessions import UpstreamFailure
    return (not isinstance(exc, UpstreamFailure) or exc.status in (408,409,429) or exc.status >= 500)
