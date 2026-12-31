"""Offline, account-scoped retrieval of selected bytes into Code Interpreter."""
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

import test_venture
from venture_parts import execute_parts, input_handle, large_inputs, parts_tool


def request(handle, *ranges):
    return dict(name='venture_parts', arguments=json.dumps(dict(handle=handle, ranges=ranges)))


class PartsTests(unittest.TestCase):
    setUpClass = classmethod(test_venture.VentureTests.setUpClass.__func__)
    token = test_venture.VentureTests.token
    headers = test_venture.VentureTests.headers
    tearDown = test_venture.VentureTests.tearDown

    def setUp(self):
        test_venture.VentureTests.setUp(self)
        self.enterContext(patch('venture_parts.INLINE_BYTES', 8))
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            archive.writestr('src/', '')
            archive.writestr('src/main.swift', '0123456789abcdef', compress_type=zipfile.ZIP_DEFLATED)
            archive.writestr('asset.raw', b'\xffABCDEFGH\x00')
            archive.writestr('empty.txt', b'')
        self.raw = stream.getvalue()
        self.row = self.submit(self.cid, self.a)
        self.file, self.small, self.binary = json.loads(self.row['inputs_json'])
        self.handle = input_handle(self.file)
        self.calls = []
        self.enterContext(patch.object(self.service, 'call_json', side_effect=self.upload))

    def submit(self, cid, headers):
        options = dict(clientRequestId='parts-request-01', message='Read sources',
                       model='gpt-6.3-astra', runOptions={'codeInterpreter': True})
        result = self.client.post('/api/projects/' + cid + '/runs',
            headers={**headers, 'X-OpenAI-Key': 'sk-test-parts'}, data={
                'options': json.dumps(options),
                'attachments': [(io.BytesIO(self.raw), 'source.ZIP'),
                                (io.BytesIO(b'12345678'), 'inline.txt'),
                                (io.BytesIO(b'0123456789'), 'large.bin')]})
        self.assertEqual(result.status_code, 202, result.json)
        return self.service.row(result.json['runId'])

    def upload(self, key, method, endpoint, **kwargs):
        self.assertEqual(method, 'POST')
        name, stream, mime = kwargs['files']['file']
        self.assertEqual(mime, 'application/zip')
        with zipfile.ZipFile(io.BytesIO(stream.read())) as archive:
            files = {entry: archive.read(entry) for entry in archive.namelist()}
        self.calls.append((endpoint, name, kwargs.get('data'), files))
        return {'id': 'provider-file-' + str(len(self.calls))}

    def test_exact_ranges_manifest_and_provider_reuse(self):
        self.assertTrue(parts_tool()['strict'])
        self.assertEqual(large_inputs(self.service, self.row),
                         {self.handle: self.file, input_handle(self.binary): self.binary})
        call = request(self.handle, dict(index=1, offset=3, bytes=5), dict(index=2, offset=2, bytes=7),
                       dict(index=1, offset=0, bytes=0), dict(index=-1, offset=5, bytes=8),
                       dict(index=3, offset=0, bytes=0))
        result, extras = execute_parts(self.service, self.row, call, 'test')
        self.assertEqual(extras, [])
        self.assertTrue(result.get('transferred'), result)
        endpoint, name, data, files = self.calls[0]
        self.assertEqual((endpoint, name), ('/files', result['name']))
        self.assertEqual(data['expires_after[seconds]'], '86400')
        self.assertEqual(data['purpose'], 'user_data')
        plan = json.loads(files.pop('ranges.json'))
        self.assertEqual(plan, result['ranges'])
        self.assertEqual([files[p['file']] for p in plan],
                         [b'34567', b'BCDEFGH', b'0123456789abcdef', self.raw[5:13], b''])
        self.assertFalse(any('/' in name for name in files))
        self.assertNotIn(str(self.root), str(result))
        again, _ = execute_parts(self.service, self.row, call, 'test')
        self.assertTrue(again['alreadyAvailable'])
        self.assertEqual(len(self.calls), 1)
        container_row = dict(self.row, container_id='cntr_test')
        result, _ = execute_parts(self.service, container_row,
            request(input_handle(self.binary), dict(index=-1, offset=5, bytes=5)), 'test')
        self.assertTrue(result['transferred'])
        self.assertEqual(self.calls[1][0], '/containers/cntr_test/files')
        self.assertEqual(self.calls[1][3]['range-01.bin'], b'56789')
        with self.service.db() as db:
            stored = db.execute('SELECT provider_id,container_id FROM context_uploads WHERE run_id=? '
                                'ORDER BY provider_id', (self.row['id'],)).fetchall()
        self.assertEqual([tuple(item) for item in stored],
                         [('provider-file-1', None), ('provider-file-2', 'cntr_test')])

    def test_account_chat_and_retained_path_isolation(self):
        call = request(self.handle, dict(index=-1, offset=0, bytes=1))
        for headers, cid in [(self.a, 'venture_other_000001'), (self.b, 'venture_other_000002')]:
            created = self.client.post('/api/venture/conversations', headers=headers, json={'id': cid})
            self.assertEqual(created.status_code, 201, created.json)
            other = self.submit(cid, headers)
            self.assertNotIn(self.handle, large_inputs(self.service, other))
            self.assertIn('error', execute_parts(self.service, other, call, 'test')[0])
            # Even a stale persisted descriptor cannot redirect a read into another chat.
            redirected = dict(other, inputs_json=self.row['inputs_json'])
            self.assertEqual(large_inputs(self.service, redirected), {})
        with patch('venture_parts.reject_link', side_effect=ValueError('reparse point')):
            self.assertIn('error', execute_parts(self.service, self.row, call, 'test')[0])
        Path(self.file['path']).write_bytes(b'short')
        self.assertIn('error', execute_parts(self.service, self.row, call, 'test')[0])
        self.assertFalse(self.calls)

    def test_invalid_and_over_budget_calls_transfer_nothing(self):
        item = dict(index=1, offset=0, bytes=2)
        for bad in [dict(index=0), dict(index=99), dict(index=-2), dict(index=True),
                    dict(offset=12, bytes=6), dict(bytes=-1), dict(bytes=0, offset=1),
                    dict(path='C:/not-an-attachment')]:
            call = request(self.handle, {**item, **bad})
            self.assertIn('error', execute_parts(self.service, self.row, call, 'test')[0])
        for call in [request(self.handle), request(self.handle, *([item] * 13)),
                     request(input_handle(self.binary), item), request(input_handle(self.small), item),
                     request('../other', item), dict(name='venture_parts', arguments='[')]:
            self.assertIn('error', execute_parts(self.service, self.row, call, 'test')[0])
        disabled = dict(self.row, run_options_json='{"codeInterpreter":false}')
        self.assertIn('error', execute_parts(self.service, disabled, request(self.handle, item), 'test')[0])
        with patch('venture_parts.MAX_BYTES', 3):
            error = execute_parts(self.service, self.row, request(self.handle, item, item), 'test')[0]
            self.assertIn('16 MiB', error['error'])
        with patch('venture_parts.MAX_WORK', 7):
            call = request(self.handle, dict(index=1, offset=6, bytes=2))
            self.assertIn('256 MiB', execute_parts(self.service, self.row, call, 'test')[0]['error'])
        self.assertFalse(self.calls)
