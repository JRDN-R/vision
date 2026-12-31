"""Exercise real signed-in run submission and storage with a fake container."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import server
import sessions
import test_sessions
import test_venture
from venture_output import output_directory


class OutputTests(unittest.TestCase):
    setUpClass = classmethod(test_venture.VentureTests.setUpClass.__func__)
    token = test_venture.VentureTests.token
    headers = test_venture.VentureTests.headers
    setUp = test_venture.VentureTests.setUp
    tearDown = test_venture.VentureTests.tearDown
    complete = test_venture.VentureTests.complete

    def start(self, number=1, enabled=True):
        options = dict(clientRequestId=f'output-request-{number}', message='Create a report',
                       model='gpt-6.3-astra', runOptions=dict(codeInterpreter=True, saveToPC=enabled))
        response = self.client.post('/api/projects/'+self.cid+'/runs', headers=self.a,
                                    data={'options': json.dumps(options)})
        self.assertEqual(response.status_code, 202, response.json)
        return self.service.row(response.json['runId'])

    def retain(self, run, files, listed=()):
        response = {'output': [{'content': [{'annotations': [
            dict(type='container_file_citation', container_id='cntr_1', file_id=fid, filename=name)
            for fid, name in files]}]}]}
        listing = dict(data=[dict(id=fid, path=name, source='assistant') for fid, name in listed])
        with patch.object(self.service, 'call_json', return_value=listing), \
             patch.object(self.service, 'call', return_value=test_sessions.FakeResponse(content=b'document')) as download:
            self.service.retain_artifacts(dict(run, container_id='cntr_1'), 'sk-test-venture', response)
        return download.call_count

    def end(self, row):
        self.complete(row['id'], 'resp_'+row['id'])
        return self.service.snapshot(row['id'])['artifacts']

    def artifact_url(self, row, artifact):
        return f"/api/projects/{self.cid}/runs/{row['id']}/artifacts/{artifact['id']}"

    def test_worker_runs_without_browser_and_reopens_with_download(self):
        row = self.start()
        fake = test_sessions.SessionTests()
        with patch.object(sessions.requests, 'request', side_effect=fake.fake_calls) as calls, \
             patch.object(self.venture.funding, 'prepare_live'):
            self.assertTrue(self.service.work_once())
        self.assertNotIn('saveToPC', calls.call_args_list[0].kwargs['json'])
        chat = self.client.get(self.path, headers=self.a).json
        self.assertEqual(chat['runs'][0]['status'], 'completed')
        file = chat['runs'][0]['artifacts'][0]
        self.assertTrue(file['savedToPC'])
        saved = server.app.config['DATA_DIR'] / file['pcFolder']
        self.assertEqual(next(saved.glob('*-answer.txt')).read_bytes(), b'retained deliverable')
        with self.client.get(self.artifact_url(row, file), headers=self.a) as result:
            self.assertEqual(result.data, b'retained deliverable')

    def test_duplicate_names_secure_download_restart_and_delete(self):
        row = self.start()
        files = [('one', '../../report.txt'), ('two', r'C:\temp\report.txt')]
        self.assertEqual(self.retain(row, files), 2)
        self.assertEqual(self.retain(row, files), 0)
        artifacts = self.end(row)
        self.assertEqual(len(artifacts), 2)
        self.assertTrue(all(f['savedToPC'] and f['ready'] for f in artifacts))
        self.assertNotIn(str(self.root), json.dumps(artifacts))
        directory = server.app.config['DATA_DIR'] / artifacts[0]['pcFolder']
        paths = list(directory.glob('*-report.txt'))
        self.assertEqual(len(paths), 2)
        self.assertTrue(all(p.read_bytes() == b'document' for p in paths))
        mine = self.client.get('/api/venture/storage', headers=self.a).json['aiOutputDirectory']
        theirs = self.client.get('/api/venture/storage', headers=self.b).json['aiOutputDirectory']
        self.assertEqual(directory.parent.parent, Path(mine))
        self.assertNotEqual(mine, theirs)
        for path in paths:
            path.write_bytes(b'edited on PC')
        self.service.initialize()
        self.assertEqual(self.service.snapshot(row['id'])['artifacts'], artifacts)
        url = self.artifact_url(row, artifacts[0])
        with self.client.get(url, headers=self.a) as result:
            self.assertEqual(result.data, b'document')
            self.assertIn('attachment', result.headers['Content-Disposition'])
            self.assertIn('no-store', result.headers['Cache-Control'])
        self.assertEqual(self.client.get(url, headers=self.b).status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 401)
        self.assertEqual(self.client.delete(self.path, headers=self.a).status_code, 200)
        self.assertFalse(directory.parent.exists())
        self.assertEqual(self.client.get(url, headers=self.a).status_code, 404)

    def test_export_is_opt_in_skips_unrelated_prior_files_and_handles_cache(self):
        old = [('first', 'before.txt')]
        row = self.start(enabled=False)
        self.retain(row, old)
        self.assertNotIn('savedToPC', self.end(row)[0])
        empty = self.start(2)
        self.retain(empty, [])
        self.assertEqual(self.end(empty), [])
        self.assertFalse((server.app.config['DATA_DIR'] / 'AI Output').exists())
        row = self.start(3)
        self.assertEqual(self.retain(row, [], old + [('second', 'new.txt')]), 1)
        files = self.end(row)
        self.assertEqual([f['name'] for f in files if f.get('savedToPC')], ['new.txt'])
        row = self.start(4)
        self.assertEqual(self.retain(row, old), 0)
        cached = self.end(row)[0]
        self.assertTrue(cached['savedToPC'])
        saved = next(f['pcFolder'] for f in files if f.get('savedToPC'))
        result = self.client.post(self.path+'/truncate', headers=self.a, json={'runId':row['id']})
        self.assertEqual(result.status_code, 200, result.json)
        data = server.app.config['DATA_DIR']
        self.assertFalse((data/cached['pcFolder']).exists())
        self.assertTrue((data/saved).is_dir())

    def test_failed_copy_does_not_break_download_or_leak_server_error(self):
        row = self.start()
        with patch('venture_output.shutil.copyfileobj', side_effect=OSError('private location')):
            self.retain(row, [('one', 'report.txt')])
        artifact = self.end(row)[0]
        self.assertIs(artifact['savedToPC'], False)
        self.assertNotIn('pcFolder', artifact)
        self.assertNotIn('private location', json.dumps(artifact))
        self.assertFalse(list((server.app.config['DATA_DIR']/'AI Output').rglob('*.part')))
        with self.client.get(self.artifact_url(row, artifact), headers=self.a) as result:
            self.assertEqual(result.data, b'document')

    def test_reused_container_keeps_new_inline_link_unambiguous(self):
        first = self.start()
        old, new = [('one', 'report.txt')], [('two', 'report.txt')]
        self.retain(first, old)
        previous = self.end(first)[0]
        row = self.start(2)
        self.assertEqual(self.retain(row, new, old + new), 1)
        artifacts = self.end(row)
        self.assertEqual([f['name'] for f in artifacts], ['report.txt'])
        self.assertNotEqual(artifacts[0]['id'], previous['id'])
        with self.client.get(self.artifact_url(first, previous), headers=self.a) as result:
            self.assertEqual(result.data, b'document')

    def test_account_cleanup_is_isolated(self):
        row = self.start()
        self.retain(row, [('one', 'report.txt')])
        self.end(row)
        data = server.app.config['DATA_DIR']
        other = output_directory(data, 'firebase:bob')
        other.mkdir()
        server.account_admin.erase_files('firebase:alice', *server.account_admin.owned('firebase:alice'))
        self.assertFalse(output_directory(data, 'firebase:alice').exists())
        self.assertTrue(other.exists())


if __name__ == '__main__':
    unittest.main()
