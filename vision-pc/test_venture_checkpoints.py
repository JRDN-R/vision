"""Offline drills: no real keys, model requests, network, or production DB."""
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import sessions
import test_sessions
import test_venture
import venture_checkpoints


def member(fid, data, source='assistant'):
    return dict(id=fid, source=source, container_id='cntr_job',
                path='/mnt/data/'+fid+'.txt', bytes=len(data))


class CheckpointTests(unittest.TestCase):
    setUpClass = classmethod(test_venture.VentureTests.setUpClass.__func__)
    token = test_venture.VentureTests.token
    headers = test_venture.VentureTests.headers
    tearDown = test_venture.VentureTests.tearDown

    def setUp(self):
        test_venture.VentureTests.setUp(self)
        self.enterContext(patch.object(sessions.requests, 'request', side_effect=AssertionError('offline only')))
        self.enterContext(patch.object(self.venture.funding, 'prepare_live'))
        self.enterContext(patch.object(self.service,'call_json',side_effect=self.provider))
        self.enterContext(patch.object(self.service,'call',side_effect=self.stream))
        self.calls = []
        self.responses = [dict(status='in_progress', id='resp_1')]
        self.files = {}
        self.actual = {}
        self.request_count = 0
        self.error = None
        self.list_error = None
        self.service.stop.clear()

    def provider(self, key, method, path, **kw):
        self.calls.append((method,path))
        if method=='POST' and path=='/files':
            return dict(id='file_input')
        if method=='POST' and path=='/containers':
            self.spec = kw['json']
            return dict(id='cntr_job')
        if method=='POST' and path=='/responses':
            self.request_count += 1
            self.payload = kw['json']
            self.before_submit = self.service.row(self.rid)['container_id']
            if self.error:
                raise self.error
            return self.responses.pop(0)
        if method=='GET' and path=='/responses/resp_1':
            if self.error:
                raise self.error
            return self.responses.pop(0)
        if method=='GET' and path=='/containers/cntr_job/files':
            if self.list_error:
                raise self.list_error
            if 'after' not in kw['params']:
                return dict(data=[member('evidence',b'user','user')],has_more=True,last_id='cursor')
            return dict(data=[member(k,v) for k,v in self.files.items()])
        raise AssertionError((method,path))

    def stream(self,key,method,path,**kwargs):
        self.calls.append((method,path))
        self.assertEqual(method,'GET')
        self.assertTrue(path.startswith('/containers/cntr_job/files/'))
        fid = path.split('/')[-2]
        content = self.actual.get(fid, self.files[fid])
        if isinstance(content,Exception):
            raise content
        return test_sessions.FakeResponse(content=content)

    def start(self, mode='persistent', export=True, uploads=True):
        data = {'options':json.dumps(dict(clientRequestId='checkpoint-one', message='Review',
            model='gpt-6.3-astra', runOptions=dict(mode=mode,codeInterpreter=True,saveToPC=export)))}
        if uploads:
            data['attachments']=(io.BytesIO(b'chapter one'),'chapter-1.txt')
        accepted = self.client.post('/api/projects/'+self.cid+'/runs', headers=self.a, data=data)
        self.assertEqual(accepted.status_code,202,accepted.json)
        self.rid=accepted.json['runId']
        self.assertTrue(accepted.json['checkpoint']['backups'])

    def work(self):
        self.service.update(self.rid,next_attempt=0)
        self.assertTrue(self.service.work_once())
        return self.service.snapshot(self.rid)

    def fail(self):
        self.responses.append(dict(id='resp_1', status='failed', output=[],
                                   error=dict(message='Provider failure', code='server_error')))
        return self.work()

    def download(self,artifact,expected):
        url=f"/api/projects/{self.cid}/runs/{self.rid}/artifacts/{artifact['id']}"
        with self.client.get(url,headers=self.a) as result:
            self.assertEqual(result.data,expected)
        with self.client.get(url,headers=self.b) as result:
            self.assertEqual(result.status_code,404)

    def test_empty_failure_preserves_files_no_workspace_id_returned_by_model(self):
        self.start()
        live=self.work()
        self.assertEqual('in_progress',live['status'])
        self.assertEqual(self.spec['file_ids'],['file_input'])
        self.assertNotIn(self.cid,self.spec['name'])
        self.assertEqual('cntr_job',self.before_submit)
        self.assertEqual('cntr_job',self.payload['tools'][0]['container'])
        self.assertIn('progress.md',self.payload['instructions'])
        self.assertTrue(live['checkpoint']['lastContactAt'])
        self.files['report']=b'first'
        self.service.checkpoints.monitor_once()
        snap=self.service.snapshot(self.rid)
        self.assertEqual(1,snap['checkpoint']['savedFiles'])
        self.assertTrue(snap['checkpoint']['lastCheckedAt'])
        self.assertTrue(snap['artifacts'][0]['backupAt'])
        self.download(snap['artifacts'][0], b'first')
        n=len(self.calls)
        self.service.checkpoints.monitor_once()
        self.assertEqual(n,len(self.calls))
        self.service.recover()
        self.files.update(report=b'final', extra=b'partial')
        failed=self.fail()
        self.assertEqual(failed['status'],'error')
        self.assertEqual('Provider failure',failed['error'])
        self.assertEqual(failed['checkpoint']['savedFiles'],2)
        self.assertEqual(failed['checkpoint']['savedBytes'],12)
        self.assertTrue(failed['canRecover'])
        self.assertNotIn('evidence.txt',str(failed))
        for file in failed['artifacts']:
            data=self.files[file['name'].split('.')[0]]
            self.download(file,data)
            self.assertTrue(file['savedToPC'])
            folder=self.service.app.config['DATA_DIR']/file['pcFolder']
            self.assertEqual(next(folder.glob('*-'+file['name'])).read_bytes(),data)
        self.assertIsNone(self.service.row(self.rid)['key_cipher'])
        self.assertEqual(1,self.request_count)
        self.service.checkpoints.monitor_once()
        self.assertFalse(self.service.work_once())
        self.assertEqual(self.client.delete(self.path,headers=self.a).status_code,200)
        self.assertFalse(folder.exists())

    def test_partial_text_and_public_summary_survive_empty_final_response(self):
        self.start(uploads=False)
        part=dict(id='resp_1',status='in_progress',output=[
            dict(type='reasoning',summary=[dict(type='summary_text',text='Reviewed files.'),
                                            dict(type='internal',text='hidden')]),
            dict(type='web_search_call', id='ws_one'),
            dict(type='message',content=[dict(type='output_text',text='Partial answer')])])
        self.responses=[part,part]
        self.work()
        snap=self.work()
        self.assertEqual('Partial answer',snap['text'])
        self.assertEqual(snap['checkpoint']['tools']['web'],1)
        self.assertEqual('Reviewed files.',snap['checkpoint']['summary'])
        self.assertNotIn('hidden',str(snap))
        snap=self.fail()
        self.assertEqual(snap['checkpoint']['textChars'],14)
        self.assertEqual('Partial answer',snap['text'])
        self.assertTrue(snap['checkpoint']['lastSavedAt'])
        self.assertNotIn('partialText',str(snap['checkpoint']))
        self.assertEqual(snap['checkpoint']['events'][-1]['label'],'Run failed')

    def test_one_truncated_file_does_not_block_others_and_retries_only_downloads(self):
        self.start(export=False,uploads=False)
        self.work()
        self.files.update(draft=b'good draft',rest=b'abc')
        self.actual['draft']=b'bad'
        waiting=self.fail()
        self.assertEqual('saving',self.service.row(self.rid)['status'])
        self.assertEqual('Retrying file backup',waiting['phase'])
        self.assertTrue(waiting['checkpoint']['warning'])
        self.assertEqual(waiting['checkpoint']['savedFiles'],1)
        self.assertEqual(waiting['artifacts'][1]['name'],'rest.txt')
        self.assertNotIn('savedToPC',waiting['artifacts'][1])
        self.assertFalse(list(self.root.rglob('*.part')))
        self.service.recover()
        self.actual.clear()
        failed=self.work()
        self.assertEqual('error',failed['status'])
        self.assertEqual(2,failed['checkpoint']['savedFiles'])
        self.assertFalse(failed['checkpoint']['warning'])
        self.assertEqual(1,self.request_count)
        self.assertEqual(1,self.calls.count(('GET','/responses/resp_1')))
        self.assertFalse((self.service.app.config['DATA_DIR']/'AI Output').exists())

    def test_bounded_retry_and_no_clobber_on_broken_replacement(self):
        self.start()
        self.work()
        self.files['draft']=b'good'
        self.service.checkpoints.monitor_once()
        self.files['draft']=b'draft with changes'
        self.actual['draft']=sessions.UpstreamFailure('do not show this message',503)
        with patch.object(venture_checkpoints,'RETRIES',(1,)):
            self.fail()
            final=self.work()
        self.assertEqual(final['status'],'error')
        self.assertTrue(final['checkpoint']['warning'])
        self.assertNotIn('do not show',str(final))
        self.download(final['artifacts'][0],b'good')
        self.assertIsNone(self.service.row(self.rid)['key_cipher'])
        self.assertEqual(1,self.request_count)

    def test_lost_submission_preserves_files_without_any_paid_retry(self):
        self.start()
        self.error=sessions.UpstreamFailure('connection lost',503)
        self.files['early']=b'early'
        self.work()
        self.assertEqual('saving',self.service.row(self.rid)['status'])
        self.service.recover()
        final=self.work()
        self.assertEqual('error',final['status'])
        self.download(final['artifacts'][0],b'early')
        self.assertEqual(1,self.request_count)
        self.assertFalse(self.service.work_once())

    def test_expired_workspace_reports_warning_without_losing_prior_backup(self):
        self.start()
        self.work()
        self.files['draft']=b'draft text'
        self.service.checkpoints.monitor_once()
        self.list_error=sessions.UpstreamFailure('workspace expired',410)
        snap=self.fail()
        self.assertTrue(snap['checkpoint']['warning'])
        self.assertEqual('error',snap['status'])
        self.download(snap['artifacts'][0], b'draft text')

    def test_ordinary_stream_tracks_workspace_before_terminal_item(self):
        self.start('standard',uploads=False)
        self.service.update(self.rid,status='submitting')
        stream=test_sessions.FakeResponse(events=[
            dict(type='response.created',response=self.responses[0]),
            dict(type='response.output_item.added',item=dict(type='code_interpreter_call',
                 id='ci_1',container_id='cntr_job',status='in_progress')),
            dict(type='response.output_text.delta',delta='saved text')])
        self.service.consume(self.rid,stream)
        self.files['work']=b'web'
        self.service.checkpoints.monitor_once()
        snap=self.service.snapshot(self.rid)
        self.assertEqual(1,snap['checkpoint']['tools']['code'])
        self.assertEqual('saved text',snap['text'])
        self.assertEqual(1,snap['checkpoint']['savedFiles'])
        self.assertEqual(0,self.request_count)

    def test_failed_workspace_creation_never_reposts(self):
        self.start()
        with patch.object(self.service,'call_json',side_effect=sessions.UpstreamFailure('timeout',503)) as api:
            self.service.update(self.rid, inputs_json='[]')
            self.work()
            final=self.work()
        self.assertEqual('error', final['status'])
        self.assertEqual(1, api.call_count)
        self.assertEqual(0, self.request_count)

    def test_a_truncated_final_item_cannot_shorten_the_saved_answer(self):
        self.start(uploads=False)
        self.work()
        self.service.update(self.rid,text='Report with details')
        self.responses.append(dict(id='resp_1',status='failed',output=[
            dict(type='message',content=[dict(type='output_text',text='Report')])]))
        self.assertEqual('Report with details',self.work()['text'])


if __name__=='__main__':
    unittest.main()
