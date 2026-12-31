"""Offline checks of staged phone attachments using temporary PC storage."""
import hashlib
import io
import json
import os
from pathlib import Path
import time
import unittest
from unittest.mock import patch
import zipfile

import server
import test_venture
from venture_uploads import CHUNK_BYTES, LEGACY_CHUNK_BYTES, MAX_PENDING, RESERVE, UPLOAD_LIMIT


class UploadTests(unittest.TestCase):
    setUpClass = classmethod(test_venture.VentureTests.setUpClass.__func__)
    token = test_venture.VentureTests.token
    headers = test_venture.VentureTests.headers
    tearDown = test_venture.VentureTests.tearDown

    def setUp(self):
        test_venture.VentureTests.setUp(self)
        self.request_id = 'phone-upload-001'
        self.url = self.path + '/transfers/' + self.request_id
        self.uploads = self.venture.uploads
        self.directory = self.venture.root(self.cid) / '.transfers'
        self.files = [dict(name='test.txt', size=3, mime='text/plain')]

    def begin(self, suffix='', headers=None):
        return self.client.post(self.url + suffix, headers=self.a if headers is None else headers,
                                json={'files': self.files})

    def put(self, data=b'abc', index=0, offset=0, sha=None, headers=None):
        url = f'{self.url}/{index}?offset={offset}'
        if sha:
            url += '&sha256=' + sha
        return self.client.put(url, headers=headers or self.a, content_type='application/octet-stream', data=data)

    def submit(self, headers=None):
        return self.client.post('/api/projects/' + self.cid + '/runs', headers=headers or self.a, json=dict(
            clientRequestId=self.request_id, model='gpt-6.3-astra', message='Read my files',
            runOptions={'codeInterpreter': True}, stagedFiles=self.files))

    def assert_pending(self, count):
        with server.connect_db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM venture_transfers').fetchone()[0], count)
        if count == 0:
            self.assertFalse(list(self.directory.glob('*')))

    def test_interrupted_legacy_body_then_retry_text_only(self):
        url = '/api/projects/' + self.cid + '/runs'
        options = dict(clientRequestId=self.request_id, model='gpt-6.3-astra', message='Try again')
        body = (b'--phone\r\nContent-Disposition: form-data; name="options"\r\n\r\n'
                + json.dumps(options).encode() + b'\r\n--phone\r\nContent-Disposition: form-data; '
                b'name="attachments"; filename="source.zip"\r\n\r\nPK')
        failed = self.client.post(url, headers=self.a, content_type='multipart/form-data; boundary=phone', data=body)
        self.assertEqual(failed.status_code, 400, failed.json)
        self.assertIn('incomplete', failed.json['error'])
        self.assertNotIn('clientRequestId', failed.json['error'])
        with server.connect_db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM project_runs').fetchone()[0], 0)
        accepted = self.client.post(url, headers=self.a, json=options)
        self.assertEqual(accepted.status_code, 202, accepted.json)
        self.assertEqual(self.client.post(url, headers=self.a, json=options).json['runId'], accepted.json['runId'])

    def test_zip_and_pdf_resume_after_restart_then_download_once_accepted(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('src/notes.txt', b'x' * CHUNK_BYTES)
        raw = archive.getvalue()
        pdf = b'%PDF-1.7\n%%EOF\n'
        self.files = [dict(name='overview.pdf', size=len(pdf), mime='application/pdf'),
                      dict(name='source.zip', size=len(raw), mime='application/zip')]
        start = self.begin()
        self.assertEqual(start.status_code, 200, start.json)
        self.assertEqual(start.json['chunkBytes'], CHUNK_BYTES)
        self.assertEqual(start.json['received'], [0, 0])
        self.assertEqual(self.put(pdf).json['received'], len(pdf))
        first = raw[:CHUNK_BYTES]
        self.assertEqual(self.put(first, 1, sha=hashlib.sha256(first).hexdigest()).json['received'], CHUNK_BYTES)
        self.uploads.initialize()
        self.assertEqual(self.begin().json['received'], [len(pdf), CHUNK_BYTES])
        self.assertEqual(self.submit().status_code, 409)
        self.assertEqual(self.put(raw[CHUNK_BYTES:], 1, CHUNK_BYTES).json['received'], len(raw))
        accepted = self.submit()
        self.assertEqual(accepted.status_code, 202, accepted.json)
        rid = accepted.json['runId']
        self.assert_pending(0)
        self.assertTrue(self.begin().json['accepted'])
        self.assertEqual(self.submit().json['runId'], rid)
        self.assertEqual(self.client.delete(self.url, headers=self.a).status_code, 200)
        inputs = json.loads(self.service.row(rid)['inputs_json'])
        for index, expected in enumerate([pdf, raw]):
            self.assertEqual(Path(inputs[index]['path']).read_bytes(), expected)
            url = f'{self.path}/uploads/{rid}/{index}'
            self.assertEqual(self.client.get(url, headers=self.b).status_code, 404)
            with self.client.get(url, headers=self.a) as downloaded:
                self.assertEqual(downloaded.data, expected)

    def test_partial_reordered_changed_and_duplicate_pieces(self):
        self.files[0]['size'] = CHUNK_BYTES + 3
        self.assertEqual(self.begin().status_code, 200)
        self.assertEqual(self.put(offset=CHUNK_BYTES).status_code, 409)
        self.assertEqual(self.put(offset=1).status_code, 400)
        self.assertEqual(self.put().status_code, 409)
        self.assertEqual(self.put(b'X' * CHUNK_BYTES, sha='0' * 64).status_code, 409)
        self.assertEqual(self.begin().json['received'], [0])
        for _ in range(2):
            self.assertEqual(self.put(b'X' * CHUNK_BYTES).json['received'], CHUNK_BYTES)
        self.assertEqual(self.put(b'Y' * CHUNK_BYTES).status_code, 409)
        self.assertEqual(self.submit().status_code, 409)
        self.files[0]['name'] = 'different.txt'
        self.assertEqual(self.begin().status_code, 409)
        self.assertEqual(self.submit().status_code, 409)
        with server.connect_db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM project_runs').fetchone()[0], 0)

    def test_scoped_access_and_idempotent_cancellation(self):
        self.assertEqual(self.begin(headers={}).status_code, 401)
        self.assertEqual(self.begin().status_code, 200)
        self.assertEqual(self.begin(headers=self.b).status_code, 404)
        self.assertEqual(self.put(headers=self.b).status_code, 404)
        self.assertEqual(self.put().status_code, 200)
        self.assertEqual(self.client.delete(self.url, headers=self.b).status_code, 404)
        self.assertEqual(self.submit(headers=self.b).status_code, 404)
        self.assertEqual(self.begin().json['received'], [3])
        for _ in range(2):
            self.assertEqual(self.client.delete(self.url, headers=self.a).status_code, 200)
        self.assert_pending(0)
        self.assertEqual(self.put().status_code, 404)
        self.assertEqual(self.submit().status_code, 409)

    @patch('venture_uploads.shutil.disk_usage')
    def test_manifest_limits_and_account_reservations(self, usage):
        usage.return_value.free = 2 * UPLOAD_LIMIT + RESERVE
        for files in ([], self.files * 21, [dict(name='a', size=-1)], [dict(name='a', size=True)],
                      [dict(name='../../escape.txt', size=1)], [dict(name=r'..\escape.txt', size=1)],
                      [dict(name='a', size=1, path='elsewhere')]):
            self.files = files
            self.assertEqual(self.begin().status_code, 400)
        self.files = [dict(name='a', size=UPLOAD_LIMIT + 1)]
        self.assertEqual(self.begin().status_code, 413)
        self.files[0]['size'] = UPLOAD_LIMIT
        for suffix in ('', '-2'):
            self.assertEqual(self.begin(suffix).status_code, 200)
        self.assertEqual(self.begin('-3').status_code, 429)
        self.assertEqual(self.client.delete(self.url, headers=self.a).status_code, 200)
        self.files[0]['size'] = 1
        for i in range(MAX_PENDING - 1):
            self.assertEqual(self.begin('more' + str(i)).status_code, 200)
        self.assertEqual(self.begin('last').status_code, 429)
        self.assert_pending(MAX_PENDING)

    def test_expiry_and_chat_deletion_remove_pending_files(self):
        for action in ('expire', 'delete'):
            self.assertEqual(self.begin().status_code, 200)
            self.assertEqual(self.put().status_code, 200)
            self.assertTrue(list(self.directory.glob('*/*.part')))
            if action == 'expire':
                with server.connect_db() as db:
                    db.execute('UPDATE venture_transfers SET updated_at=0')
                self.uploads.next_sweep = 0
                self.uploads.prune()
            else:
                deleted = self.client.delete(self.path, headers=self.a)
                self.assertEqual(deleted.status_code, 200, deleted.json)
            self.assert_pending(0)

    def test_failed_write_and_changed_piece_never_enqueue(self):
        self.assertEqual(self.begin().status_code, 200)
        with patch('venture_uploads.os', wraps=os) as system:
            system.fsync.side_effect = OSError('private PC path')
            failure = self.put()
            system.fsync.assert_called_once()
        self.assertEqual(failure.status_code, 503, failure.json)
        self.assertNotIn('private PC path', failure.get_data(as_text=True))
        self.assertEqual(self.begin().json['received'], [0])
        self.assertEqual(self.put().status_code, 200)
        next(self.directory.glob('*/*.part')).write_bytes(b'xyz')
        failure = self.submit()
        self.assertEqual(failure.status_code, 409, failure.json)
        self.assertNotIn(str(self.root), failure.get_data(as_text=True))
        with server.connect_db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM project_runs').fetchone()[0], 0)

    def test_invalid_zip_is_discarded_before_acceptance(self):
        self.files[0]['name'] = 'a' * 200 + '.zip'
        self.assertEqual(self.begin().status_code, 200)
        self.assertEqual(self.put().status_code, 200)
        result = self.submit()
        self.assertEqual(result.status_code, 400, result.json)
        self.assertIn('ZIP', result.get_data(as_text=True))
        self.assert_pending(0)

    def test_empty_files_do_not_require_a_chunk(self):
        self.files = [dict(name='empty.txt', size=0)]
        self.assertEqual(self.begin().json['received'], [0])
        self.assertEqual(self.put().status_code, 409)
        accepted = self.submit()
        self.assertEqual(accepted.status_code, 202, accepted.json)
        inputs = json.loads(self.service.row(accepted.json['runId'])['inputs_json'])
        self.assertEqual(Path(inputs[0]['path']).read_bytes(), b'')
        self.assert_pending(0)

    @patch('venture_uploads.shutil.disk_usage')
    def test_twenty_gib_last_chunk_without_allocating_a_large_file(self, usage):
        self.assertEqual(UPLOAD_LIMIT, 20 * 1024 ** 3)
        self.files[0]['size'] = UPLOAD_LIMIT
        usage.return_value.free = UPLOAD_LIMIT + RESERVE - 1
        self.assertEqual(self.begin().status_code, 507)
        self.assert_pending(0)
        usage.return_value.free += 1
        self.assertEqual(self.begin().json['chunkBytes'], 8 * 1024 ** 2)
        offset = UPLOAD_LIMIT - CHUNK_BYTES
        hashes = [['0' * 64] * (offset // CHUNK_BYTES)]
        with server.connect_db() as db:
            db.execute('UPDATE venture_transfers SET hashes=?', (json.dumps(hashes),))
        usage.return_value.free = CHUNK_BYTES + RESERVE
        self.assertEqual(self.begin().json['received'], [offset])
        with patch('venture_uploads.save_piece', return_value=None) as write:
            last = self.put(b'X' * CHUNK_BYTES, offset=offset)
            self.assertEqual(last.status_code, 200, last.json)
            self.assertEqual(write.call_args.args[1], offset)
            self.assertEqual(last.json['received'], UPLOAD_LIMIT)
        self.assertEqual(self.put(offset=UPLOAD_LIMIT).status_code, 400)

    def test_legacy_two_mib_resume_after_schema_upgrade(self):
        data = b'A' * LEGACY_CHUNK_BYTES
        self.files[0]['size'] = len(data) + 3
        folder = self.uploads._folder(self.cid, 'firebase:alice', self.request_id)
        folder.mkdir(parents=True)
        (folder / '0-0.part').write_bytes(data)
        with server.connect_db() as db:
            db.execute('DROP TABLE venture_transfers')
            db.execute('''CREATE TABLE venture_transfers (
                cid TEXT NOT NULL, uid TEXT NOT NULL, client_id TEXT NOT NULL,
                files TEXT NOT NULL, hashes TEXT NOT NULL, total INTEGER NOT NULL,
                updated_at REAL NOT NULL, PRIMARY KEY(cid,client_id))''')
            db.execute('INSERT INTO venture_transfers VALUES(?,?,?,?,?,?,?)',
                       (self.cid, 'firebase:alice', self.request_id, json.dumps(self.files),
                        json.dumps([[hashlib.sha256(data).hexdigest()]]), len(data) + 3, time.time()))
        self.uploads.initialize()
        resume = self.begin().json
        self.assertEqual(resume['chunkBytes'], LEGACY_CHUNK_BYTES)
        self.assertEqual(resume['received'], [len(data)])
        self.assertEqual(self.put(offset=len(data)).json['received'], len(data) + 3)
        accepted = self.submit()
        self.assertEqual(accepted.status_code, 202, accepted.json)
        inputs = json.loads(self.service.row(accepted.json['runId'])['inputs_json'])
        self.assertEqual(Path(inputs[0]['path']).read_bytes(), data + b'abc')
        self.assert_pending(0)

    def test_uncommitted_tail_is_replaced_and_rechecked(self):
        data = b'A' * CHUNK_BYTES
        self.files[0]['size'] = len(data) + 3
        self.assertEqual(self.begin().status_code, 200)
        self.assertEqual(self.put(data).status_code, 200)
        with next(self.directory.glob('*/*.part')).open('ab') as stream:
            stream.write(b'extra bytes written before crash')
        self.uploads.initialize()
        self.assertEqual(self.begin().json['received'], [len(data)])
        self.assertEqual(self.put(offset=len(data)).status_code, 200)
        with patch.object(self.uploads, '_verify', wraps=self.uploads._verify) as verify:
            accepted = self.submit()
            self.assertEqual(accepted.status_code, 202, accepted.json)
            verify.assert_called_once()
        inputs = json.loads(self.service.row(accepted.json['runId'])['inputs_json'])
        self.assertEqual(Path(inputs[0]['path']).read_bytes(), data + b'abc')

    def test_linked_input_survives_cancellation_and_reused_id(self):
        self.assertEqual(self.begin().status_code, 200)
        self.assertEqual(self.put().status_code, 200)
        directory = self.venture.run_directory(self.cid, '0' * 32)
        directory.mkdir(parents=True)
        source = next(self.directory.glob('*/*.part'))
        inputs = self.uploads.materialize(self.cid, 'firebase:alice', self.request_id, self.files, directory)
        retained = Path(inputs[0]['path'])
        self.assertTrue(retained.samefile(source))
        self.assertEqual(self.client.delete(self.url, headers=self.a).status_code, 200)
        self.assertEqual(self.begin().status_code, 200)
        self.assertEqual(self.put(b'xyz').status_code, 200)
        self.assertEqual(source.read_bytes(), b'xyz')
        self.assertEqual(retained.read_bytes(), b'abc')

    def test_without_hard_links_copy_and_verify(self):
        self.assertEqual(self.begin().status_code, 200)
        self.assertEqual(self.put().status_code, 200)
        with patch('venture_uploads.os', wraps=os) as system:
            system.link.side_effect = OSError('No hard links on this filesystem')
            accepted = self.submit()
            self.assertEqual(accepted.status_code, 202, accepted.json)
            system.link.assert_called_once()
        inputs = json.loads(self.service.row(accepted.json['runId'])['inputs_json'])
        self.assertEqual(Path(inputs[0]['path']).read_bytes(), b'abc')
        self.assert_pending(0)
