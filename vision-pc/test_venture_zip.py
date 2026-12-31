"""Exercise archive preparation and authenticated upload without external calls."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import test_venture
from test_sessions import FakeResponse
from venture_files import Preparation, PART_BYTES, _batches, check_zip, zip_preview


def packed(entries):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in entries:
            archive.writestr(name, data)
    return stream.getvalue()


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / 'source.zip'

    def test_unsafe_archives_fail_before_any_preview(self):
        link = zipfile.ZipInfo('symlink.py')
        link.external_attr = 0o120777 << 16
        for member in ('../exit.py', r'folder\..\exit.py', '/root.py', 'C:/user.py', link):
            with self.subTest(member=member):
                self.path.write_bytes(packed([(member, 'forbidden')]))
                with self.assertRaisesRegex(ValueError, 'unsafe'):
                    check_zip(self.path)
                with self.assertRaisesRegex(ValueError, 'unsafe'):
                    zip_preview(self.path, self.path.name)
        self.path.write_bytes(b'not a zip')
        with self.assertRaisesRegex(ValueError, 'could not be opened'):
            check_zip(self.path)
        self.path.write_bytes(packed([('large.txt', b'0' * 1_100_000)]))
        with self.assertRaisesRegex(ValueError, 'expansion ratio'):
            check_zip(self.path)
        entries = [(f'{n}.txt', '') for n in range(2001)]
        self.path.write_bytes(packed(entries + [('../late.py', 'forbidden')]))
        with self.assertRaisesRegex(ValueError, 'unsafe'):
            check_zip(self.path)

    def test_batch_coverage_and_64_bit_offsets(self):
        small, huge = zipfile.ZipInfo('a'), zipfile.ZipInfo('b')
        small.file_size, huge.file_size = 9, 20 * 1024**3 - 9
        batches = list(_batches([small, huge]))
        self.assertEqual(sum(length for part in batches for _,_,length in part), 20 * 1024**3)
        self.assertGreater(batches[-1][0][1], 2**34)
        self.assertTrue(all(sum(length for _,_,length in part) <= PART_BYTES for part in batches))
        self.assertEqual([off for part in batches for i,off,_ in part if i == 1],
                         list(range(0, huge.file_size, PART_BYTES)))

    def test_large_project_uses_all_parts_and_skips_small_document_worker(self):
        entries = [(f'src/{n}.swift', f'let value = {n}') for n in range(2001)]
        self.path.write_bytes(packed(entries + [('manual.pdf', 'example')]))
        check_zip(self.path)
        result, docs = zip_preview(self.path, self.path.name)
        self.assertFalse(docs)
        self.assertEqual(result['partCount'], 2)
        self.assertTrue(any('2000.swift' in item['location'] for item in result['artifacts'][1:]))
        self.assertEqual(len(result['artifacts']), 77)
        with patch('venture_files.MAX_DIRECTORY', 64):
            with self.assertRaisesRegex(ValueError, 'directory'):
                check_zip(self.path)

    def test_inventory_lists_members_beyond_preview_limit(self):
        entries = [('first.swift', 'x' * 70000 + 'hidden tail'), ('binary.py', b'\0not text')]
        entries.extend((f'folder/{i}.js', f'const i={i}') for i in range(200))
        self.path.write_bytes(packed(entries))
        preview, docs = zip_preview(self.path, self.path.name)
        self.assertFalse(docs)
        self.assertEqual(len(preview['artifacts']), 151)
        self.assertIn('folder/199.js', preview['artifacts'][0]['text'])
        self.assertIn('partial', preview['warnings'][0])
        self.assertNotIn('hidden tail', str(preview))
        self.assertNotIn('not text', str(preview))
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])


class VentureArchiveTests(unittest.TestCase):
    setUpClass = classmethod(test_venture.VentureTests.setUpClass.__func__)
    token = test_venture.VentureTests.token
    headers = test_venture.VentureTests.headers
    setUp = test_venture.VentureTests.setUp
    tearDown = test_venture.VentureTests.tearDown

    def test_pc_only_zip_followup_reads_binary_without_uploading_whole_project(self):
        from venture_parts import input_handle
        source = packed([('main.py', 'print(123)'), ('data/resource.bin', b'the selected data')])
        options = dict(clientRequestId='venture-parts', message='Use the data', model='gpt-6.3-astra',
                       runOptions={'codeInterpreter': True})
        accepted = self.client.post('/api/projects/'+self.cid+'/runs', headers=self.a, data={
            'attachments': [(io.BytesIO(source), 'project.zip')], 'options': json.dumps(options)})
        self.assertEqual(accepted.status_code, 202, accepted.json)
        rid = accepted.json['runId']
        file = json.loads(self.service.row(rid)['inputs_json'])[0]
        handle = input_handle(file)
        packages, submitted = [], []
        def fake(key, method, path, **kwargs):
            if path == '/files':
                packages.append(kwargs['files']['file'][1].read())
                return FakeResponse({'id': 'file_'+str(len(packages))})
            self.assertEqual((method, path), ('POST','/responses'))
            submitted.append(kwargs['json'])
            call = dict(type='function_call', name='venture_parts', call_id='call_01', arguments=json.dumps(
                dict(handle=handle, ranges=[dict(index=1, offset=4, bytes=8)])))
            reply = dict(type='message',content=[dict(type='output_text',text='Read selected resource.')])
            result = dict(id='resp_pc_'+str(len(submitted)), status='completed',
                          usage=dict(input_tokens=40,output_tokens=10), output=[call if len(submitted)==1 else reply])
            return FakeResponse(events=[dict(type='response.created',sequence_number=0,
                                             response={'id':result['id'],'status':'in_progress'}),
                                        dict(type='response.completed',sequence_number=1,response=result)])
        with patch('venture_parts.INLINE_BYTES', 64), patch.object(self.service,'call',side_effect=fake):
            self.service.work_once()
            self.service.work_once()
        row = self.service.row(rid)
        self.assertEqual(row['status'], 'completed', row.get('error'))
        self.assertEqual(len(packages), 2)
        with zipfile.ZipFile(io.BytesIO(packages[0])) as info:
            self.assertFalse(any(p.startswith('original/') for p in info.namelist()))
            records = [json.loads(line) for line in info.read('parts/part-0001.jsonl').splitlines()]
            self.assertEqual(info.read(records[0]['source']), b'print(123)')
            self.assertEqual(records[1]['path'],'data/resource.bin')
        with zipfile.ZipFile(io.BytesIO(packages[1])) as extra:
            self.assertEqual(extra.read(json.loads(extra.read('ranges.json'))[0]['file']), b'selected')
        self.assertIn(handle, json.dumps(submitted[0]))
        self.assertNotIn(str(self.root), json.dumps(submitted))
        self.assertEqual(submitted[1]['previous_response_id'], 'resp_pc_1')
        self.assertEqual(submitted[1]['instructions'], submitted[0]['instructions'])
        for request in submitted:
            self.assertEqual([t['name'] for t in request['tools'] if t['type']=='function'],['venture_parts'])
        code = next(t for t in submitted[1]['tools'] if t['type']=='code_interpreter')
        self.assertCountEqual(code['container']['file_ids'], ['file_1','file_2'])
        self.assertEqual(self.service.snapshot(rid)['contextMetrics']['providerUsage']['input_tokens'], 80)
        self.assertEqual(Path(file['path']).read_bytes(), source)

    def test_code_and_pdf_originals_reach_interpreter(self):
        pdf = b'%PDF-1.7\n% test document\n%%EOF'
        source = packed([('Sources/Main.swift', 'func inspectCounter() {}'),
                         ('utils/main.py', 'raise RuntimeError("never execute source")'),
                         ('nested/card.dat', b'\x00\xff')])
        files = [('overview.pdf', pdf), ('source.ZIP', source)]
        options = dict(clientRequestId='venture-mixed-input', message='Find inspectCounter',
                       model='gpt-6.3-astra', runOptions={'codeInterpreter': True})
        response = self.client.post('/api/projects/'+self.cid+'/runs', headers=self.a, data={
            'attachments': [(io.BytesIO(data), name) for name, data in files],
            'options': json.dumps(options)})
        self.assertEqual(response.status_code, 202, response.json)
        rid = response.json['runId']
        row = self.service.row(rid)
        for index, (name, original) in enumerate(files):
            path = Path(json.loads(row['inputs_json'])[index]['path'])
            self.assertEqual(path.parent, self.venture.root(self.cid)/'uploads'/rid)
            self.assertEqual(path.read_bytes(), original)
            url = self.path + f'/uploads/{rid}/{index}'
            with self.client.get(url, headers=self.a) as download:
                self.assertEqual(download.data, original)
            self.assertEqual(self.client.get(url, headers=self.b).status_code, 404)

        uploaded = {}

        def upload(key, method, endpoint, **kwargs):
            self.assertEqual((method, endpoint), ('POST', '/files'))
            _, stream, mime = kwargs['files']['file']
            self.assertEqual(mime, 'application/zip')
            with zipfile.ZipFile(io.BytesIO(stream.read())) as envelope:
                name = json.loads(envelope.read('PREPARATION.json'))['sourceName']
                uploaded[name] = {part: envelope.read(part) for part in envelope.namelist()}
            return {'id': 'file_'+str(len(uploaded))}

        with patch.object(self.venture, 'documents', None), patch.object(self.service, 'call_json', upload):
            payload = self.service.prepare_payload(row, 'test')
        self.assertEqual(payload['tools'][0]['type'], 'code_interpreter')
        self.assertEqual(payload['tools'][0]['container']['file_ids'], ['file_1', 'file_2'])
        self.assertEqual(uploaded['overview.pdf']['original/overview.pdf'], pdf)
        parts = uploaded['source.ZIP']
        self.assertEqual(parts['original/source.ZIP'], source)
        self.assertIn(b'nested/card.dat', parts['prepared/001-archive-inventory.txt'])
        self.assertIn(b'func inspectCounter()', parts['prepared/002-source.txt'])
        self.assertIn(b'utils/main.py', parts['prepared/003-source.txt'])
        text = payload['input'][0]['content'][0]['text']
        self.assertIn('original/source.ZIP', text)
        self.assertIn('func inspectCounter()', text)
        self.assertFalse(list(self.venture.root(self.cid).rglob('main.py')))

    def test_optional_embedded_document_preview_and_fallback(self):
        path = self.root/'mixed.zip'
        path.write_bytes(packed([('README.md', 'Instructions'), ('docs/design.pdf', b'%PDF')]))
        reader = Preparation(self.venture)
        converted = dict(artifacts=[dict(location='docs/design.pdf / page 1', text='Design')],
                         warnings=[])
        with patch.object(self.venture.documents, 'capability', return_value={'ready': True}), \
             patch.object(reader, 'document', side_effect=[converted, ValueError('Document limit'), InterruptedError()]):
            preview = reader.archive(path, path.name, self.root, 'test')
            self.assertEqual(preview['artifacts'][-1]['text'], 'Design')
            fallback = reader.archive(path, path.name, self.root, 'test')
            self.assertIn('Instructions', fallback['artifacts'][1]['text'])
            self.assertIn('could not be previewed', fallback['warnings'][0])
            with self.assertRaises(InterruptedError):
                reader.archive(path, path.name, self.root, 'test')
