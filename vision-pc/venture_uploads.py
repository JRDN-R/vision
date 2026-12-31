"""Resumable, account-owned input files. Only /runs can enqueue a model request."""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import time

from flask import jsonify, request

from owned_assets import owner_key, reject_link
from venture import CONVERSATION_ID, MIB, UPLOAD_LIMIT, disk_name


LEGACY_CHUNK_BYTES = 2 * MIB
CHUNK_BYTES = 8 * MIB
TTL = 24 * 60 * 60
MAX_PENDING = 8
RESERVE = 512 * MIB
CLIENT_ID = re.compile(r'[A-Za-z0-9_-]{1,120}')
BASE = '/api/venture/conversations/<cid>/transfers/<client_id>'


def offsets(files, hashes, chunk_bytes):
    """One committed SHA-256 per fixed-size piece. The last may be shorter."""
    return [min(f['size'], len(parts) * chunk_bytes) for f, parts in zip(files, hashes)]


def file_stamp(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError('Invalid upload file')
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def save_piece(path, offset, data, digest, stamp):
    """Verify on write, so accepting a large attachment requires no second pass.
    After an uncommitted tail or other metadata change, recheck the entire file
    at submission. Never append to a file linked into a run.
    """
    reject_link(path)
    if not offset:
        # A fresh transfer or a retry after a failed first write always creates
        # a new file. Reusing a request ID cannot overwrite a retained input.
        path.unlink(missing_ok=True)
    unchanged = not offset or file_stamp(path) == stamp
    with path.open('r+b' if offset else 'x+b') as out:
        info = os.fstat(out.fileno())
        if info.st_nlink != 1 or info.st_size < offset:
            raise ValueError('Invalid upload position')
        if info.st_size > offset:
            out.truncate(offset)
        out.seek(offset)
        if out.write(data) != len(data):
            raise OSError('Short write')
        out.flush()
        os.fsync(out.fileno())
        out.seek(offset)
        if hashlib.sha256(out.read(len(data))).hexdigest() != digest:
            raise OSError('Incomplete upload')
    return file_stamp(path) if unchanged else None


class VentureUploads:
    def __init__(self, venture):
        self.v, self.db, self.Error = venture, venture.db, venture.Error
        self.next_sweep = 0
        venture.app.post(BASE, endpoint='venture_transfer_begin')(self.begin)
        venture.app.put(BASE + '/<int:index>', endpoint='venture_transfer_chunk')(self.put_chunk)
        venture.app.delete(BASE, endpoint='venture_transfer_cancel')(self.cancel)

    def initialize(self):
        with self.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS venture_transfers (
                    cid TEXT NOT NULL, uid TEXT NOT NULL, client_id TEXT NOT NULL,
                    files TEXT NOT NULL, hashes TEXT NOT NULL, total INTEGER NOT NULL,
                    updated_at REAL NOT NULL, stamps TEXT, PRIMARY KEY(cid,client_id));
                CREATE INDEX IF NOT EXISTS venture_transfers_user ON venture_transfers(uid);
                CREATE INDEX IF NOT EXISTS venture_transfers_time ON venture_transfers(updated_at);
                CREATE TRIGGER IF NOT EXISTS venture_transfers_deleted AFTER DELETE ON venture_conversations
                    BEGIN DELETE FROM venture_transfers WHERE cid=OLD.id; END;
                CREATE TRIGGER IF NOT EXISTS venture_transfers_hidden AFTER UPDATE OF deleted_at ON venture_conversations
                    WHEN NEW.deleted_at IS NOT NULL
                    BEGIN DELETE FROM venture_transfers WHERE cid=NEW.id; END;
            ''')
            # NULL identifies in-flight v1 batches, whose 2 MiB pieces remain
            # separate until acceptance or expiry. New batches use one file per input.
            if 'stamps' not in {r[1] for r in db.execute('PRAGMA table_info(venture_transfers)')}:
                db.execute('ALTER TABLE venture_transfers ADD COLUMN stamps TEXT')
        self.next_sweep = 0
        self.prune()

    def _folder(self, cid, uid, client_id):
        # The chat and account deletion paths already purge this tree. Never
        # use client filenames or unvalidated transfer IDs for staging paths.
        if not CONVERSATION_ID.fullmatch(cid) or not CLIENT_ID.fullmatch(client_id):
            raise ValueError('Invalid transfer.')
        root = self.v.user_root(uid)
        reject_link(root.parent)
        reject_link(root)
        for part in ('conversations', cid, '.transfers', owner_key(cid + '/' + client_id)[:32]):
            root /= part
            reject_link(root)
        return root

    def _manifest(self, files):
        if not isinstance(files, list) or not 1 <= len(files) <= 20:
            raise self.Error('Attach between 1 and 20 files per message.')
        result = []
        for item in files:
            if not isinstance(item, dict) or set(item) - {'name', 'size', 'mime'}:
                raise self.Error('Invalid attachment information. Reattach the files.')
            name, size, mime = item.get('name'), item.get('size'), item.get('mime', '')
            if (not isinstance(name, str) or not name.strip(' .') or len(name) > 255
                    or re.search(r'[/\\\x00-\x1f\x7f\ud800-\udfff]', name)
                    or type(size) is not int or size < 0 or not isinstance(mime, str)):
                raise self.Error('Check the filename and size of each attachment.')
            if len(mime) > 150 or not re.fullmatch(r'[\w.+-]+/[\w.+-]+', mime, re.ASCII):
                mime = 'application/octet-stream'
            # Preserve the original extension for ZIP checks, even for long
            # names. Only the run copy's disk filename needs shortening.
            result.append(dict(name=name, size=size, mime=mime))
        if sum(f['size'] for f in result) > UPLOAD_LIMIT:
            raise self.Error('Attach up to 20 GB per message.', 413)
        return result

    def _check_space(self, needed):
        if shutil.disk_usage(self.v.app.config['DATA_DIR']).free < RESERVE + needed:
            raise self.Error('The server PC needs more free space to receive these files.', 507)

    def _lookup(self, db, cid, uid, client_id):
        self.v.lookup(cid, uid, db)
        if not CLIENT_ID.fullmatch(client_id):
            raise self.Error('Invalid upload identifier. Reattach the files.')
        return db.execute('SELECT * FROM venture_transfers WHERE cid=? AND uid=? AND client_id=?',
                          (cid, uid, client_id)).fetchone()

    def begin(self, cid, client_id):
        uid = self.v.account()
        request.max_content_length = 80 * 1024
        body = request.get_json(silent=True)
        files = self._manifest(body.get('files') if isinstance(body, dict) else None)
        size = sum(f['size'] for f in files)
        with self.v.mirror_lock, self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self._lookup(db, cid, uid, client_id)
            if db.execute('SELECT 1 FROM project_runs WHERE project_id=? AND client_id=?',
                          (cid, client_id)).fetchone():
                return jsonify(accepted=True)
            if row:
                if json.loads(row['files']) != files:
                    raise self.Error('These files differ from the original upload. Start a new message.', 409)
                hashes = json.loads(row['hashes'])
                legacy = row['stamps'] is None
                db.execute('UPDATE venture_transfers SET updated_at=? WHERE cid=? AND client_id=?',
                           (time.time(), cid, client_id))
            else:
                count, used = db.execute('SELECT COUNT(*), COALESCE(SUM(total),0) FROM venture_transfers WHERE uid=?',
                                         (uid,)).fetchone()
                if count >= MAX_PENDING or used + size > 2 * UPLOAD_LIMIT:
                    raise self.Error('Too many unfinished uploads. Finish or cancel them first. They expire after 24 hours.', 429)
                hashes = [[] for _ in files]
                legacy = False
                db.execute('''INSERT INTO venture_transfers
                           (cid,uid,client_id,files,hashes,total,updated_at,stamps) VALUES(?,?,?,?,?,?,?,?)''',
                           (cid, uid, client_id, json.dumps(files), json.dumps(hashes), size, time.time(),
                            json.dumps([None] * len(files))))
            chunk_bytes = LEGACY_CHUNK_BYTES if legacy else CHUNK_BYTES
            received = offsets(files, hashes, chunk_bytes)
            self._check_space(size - sum(received) + (size if legacy else 0))
        return jsonify(accepted=False, received=received, chunkBytes=chunk_bytes)

    def put_chunk(self, cid, client_id, index):
        uid = self.v.account()
        request.max_content_length = CHUNK_BYTES + 1
        raw = request.args.get('offset', '')
        if request.mimetype != 'application/octet-stream' or not re.fullmatch(r'[0-9]{1,12}', raw):
            raise self.Error('Send binary attachment data with a valid offset.')
        offset = int(raw)
        if not 0 <= index < 20 or offset >= UPLOAD_LIMIT:
            raise self.Error('Invalid file or upload offset.')
        # Read the bounded body before locking so a slow phone cannot block
        # chat updates. Check ownership again under the lock before writing.
        self.v.lookup(cid, uid)
        data = request.get_data(cache=False)
        digest = hashlib.sha256(data).hexdigest()
        if not data or len(data) > CHUNK_BYTES or request.args.get('sha256', digest) != digest:
            raise self.Error('The file piece was incomplete or damaged. Retry the upload.', 409)
        with self.v.mirror_lock, self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = self._lookup(db, cid, uid, client_id)
            if not row:
                raise self.Error('Upload expired. Reattach the files.', 404)
            files, hashes = json.loads(row['files']), json.loads(row['hashes'])
            legacy = row['stamps'] is None
            chunk_bytes = LEGACY_CHUNK_BYTES if legacy else CHUNK_BYTES
            if offset % chunk_bytes:
                raise self.Error('Invalid upload offset.')
            if index >= len(files) or len(data) != min(chunk_bytes, files[index]['size'] - offset):
                raise self.Error('The uploaded piece does not match the expected file size.', 409)
            received = offsets(files, hashes, chunk_bytes)[index]
            part = offset // chunk_bytes
            if offset < received and hashes[index][part] == digest:
                return jsonify(received=received)
            if offset != received:
                raise self.Error('Upload progress changed. Resume the upload.', 409, 'VISION_UPLOAD_OFFSET')
            self._check_space(len(data) + (row['total'] if legacy else 0))
            try:
                folder = self._folder(cid, uid, client_id)
                folder.mkdir(parents=True, exist_ok=True)
                if legacy:
                    save_piece(folder / f'{index}-{part}.part', 0, data, digest, None)
                    stamps = None
                else:
                    stamps = json.loads(row['stamps'])
                    stamps[index] = save_piece(folder / f'{index}.part', offset, data, digest, stamps[index])
            except (OSError, ValueError):
                raise self.Error('The PC could not save this attachment. Retry the upload.', 503) from None
            hashes[index].append(digest)
            db.execute('UPDATE venture_transfers SET hashes=?, stamps=?, updated_at=? WHERE cid=? AND client_id=?',
                       (json.dumps(hashes), json.dumps(stamps) if stamps else None, time.time(), cid, client_id))
        return jsonify(received=offset + len(data))

    def materialize(self, cid, uid, client_id, manifest, directory, start_index=0):
        """Pin complete, verified inputs in a fresh run directory. The caller
        removes the directory on any validation or transaction failure."""
        files = self._manifest(manifest)
        if start_index + len(files) > 20:
            raise self.Error('Attach up to 20 files per message.')
        try:
            with ExitStack() as handles:
                inputs, copies = self._pin(handles, cid, uid, client_id, files, directory, start_index)
                # No global lock during a fallback copy or recovery scan. All
                # inputs and outputs were opened while ownership was protected.
                for sources, out, digests, size in copies:
                    self._verify(sources, out, digests, size)
            if copies:
                self.v.lookup(cid, uid)
            return inputs
        except (OSError, ValueError):
            raise self.Error('The PC could not assemble the attachments. Reattach the files.', 409) from None

    def _pin(self, handles, cid, uid, client_id, files, directory, start_index):
        with self.v.mirror_lock:
            with self.db() as db:
                row = self._lookup(db, cid, uid, client_id)
            if not row or files != json.loads(row['files']):
                raise self.Error('The upload expired or its files changed. Reattach the files.', 409)
            hashes = json.loads(row['hashes'])
            stamps = json.loads(row['stamps']) if row['stamps'] else None
            if offsets(files, hashes, CHUNK_BYTES if stamps else LEGACY_CHUNK_BYTES) != [f['size'] for f in files]:
                raise self.Error('Wait for every attachment to finish uploading.', 409)
            folder = self._folder(cid, uid, client_id)
            if directory.parent != folder.parent.parent / 'uploads':
                raise ValueError('Invalid run directory')
            reject_link(directory.parent)
            reject_link(directory)
            inputs, copies = [], []
            needed = 0
            for index, file in enumerate(files):
                name = file['name']
                if len(name) > 120:
                    name = name[:90] + '…' + name[-29:]
                target = directory / (f'{start_index + index + 1:02d}-' + disk_name(name))
                inputs.append(dict(file, path=str(target)))
                size = file['size']
                if not size:
                    target.touch(exist_ok=False)
                    continue
                if stamps:
                    source = folder / f'{index}.part'
                    reject_link(source)
                    stamp = file_stamp(source)
                    if stamp[2] != size:
                        raise ValueError('Incomplete attachment')
                    try:
                        os.link(source, target)
                    except OSError:
                        # Filesystems without hard links need a verified copy.
                        paths = [source]
                    else:
                        if stamp != stamps[index]:
                            stream = handles.enter_context(target.open('rb'))
                            copies.append(([stream], None, hashes[index], size))
                        continue
                else:
                    paths = [folder / f'{index}-{n}.part' for n in range(len(hashes[index]))]
                needed += size
                sources = []
                for path in paths:
                    reject_link(path)
                    sources.append(handles.enter_context(path.open('rb')))
                out = handles.enter_context(target.open('xb'))
                copies.append((sources, out, hashes[index], size))
            self._check_space(needed)
            return inputs, copies

    def _verify(self, sources, out, digests, size):
        """Stream a legacy batch, changed file or copy fallback, one piece at a time."""
        remaining = size
        for index, digest in enumerate(digests):
            stream = sources[index] if len(sources) > 1 else sources[0]
            data = stream.read(LEGACY_CHUNK_BYTES if len(sources) > 1 else CHUNK_BYTES)
            if hashlib.sha256(data).hexdigest() != digest:
                raise self.Error('A saved file was damaged. Reattach the files.', 409)
            if out:
                self._check_space(len(data))
                out.write(data)
            remaining -= len(data)
        if remaining or any(stream.read(1) for stream in sources):
            raise ValueError('Incomplete attachment')
        if out:
            out.flush()
            os.fsync(out.fileno())

    def cancel(self, cid, client_id):
        uid = self.v.account()
        with self.v.mirror_lock:
            with self.db() as db:
                row = self._lookup(db, cid, uid, client_id)
            if row:
                self.discard(cid, uid, client_id)
        return jsonify(cancelled=True)

    def discard(self, cid, uid, client_id):
        """A locked temp file must never turn a committed run into an error."""
        try:
            with self.v.mirror_lock, self.db() as db:
                folder = self._folder(cid, uid, client_id)
                if folder.exists():
                    shutil.rmtree(folder)
                db.execute('DELETE FROM venture_transfers WHERE cid=? AND uid=? AND client_id=?',
                           (cid, uid, client_id))
        except (OSError, ValueError, sqlite3.Error):
            self.v.app.logger.warning('Temporary attachment cleanup deferred.')

    def prune(self):
        if time.monotonic() < self.next_sweep:
            return
        self.next_sweep = time.monotonic() + 300
        with self.v.mirror_lock:
            with self.db() as db:
                expired = db.execute('SELECT cid,uid,client_id FROM venture_transfers WHERE updated_at<?',
                                     (time.time() - TTL,)).fetchall()
            for row in expired:
                self.discard(*row)
