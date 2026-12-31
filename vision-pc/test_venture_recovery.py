"""Offline recovery drills with real account authorization and no model requests."""
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

import server
import sessions
import test_venture
import test_venture_output
import venture_parts


class RecoveryTests(unittest.TestCase):
    setUpClass = classmethod(test_venture.VentureTests.setUpClass.__func__)
    token = test_venture.VentureTests.token
    headers = test_venture.VentureTests.headers
    tearDown = test_venture.VentureTests.tearDown
    submit = test_venture.VentureTests.submit
    complete = test_venture.VentureTests.complete
    retain = test_venture_output.OutputTests.retain

    def setUp(self):
        test_venture.VentureTests.setUp(self)
        self.enterContext(patch.object(sessions.requests,'request',side_effect=AssertionError('Offline only')))
        self.opts = dict(confirmed=True,clientRequestId='confirm-recovery-1')

    def recover(self,rid,headers=None,**changes):
        return self.client.post(self.path+'/runs/'+rid+'/recover',headers=self.a if headers is None else headers,
                                json={**self.opts,**changes})

    def choose(self, model):
        prefs=self.service.local.preferences
        current=prefs.get('firebase:alice')
        return prefs.put('firebase:alice',dict(preferenceRevision=current['preferenceRevision'],
            defaultEpoch=current['defaultEpoch'],explicitModelSelection=True,
            settings=dict(model=model,maxOutputTokens=16000,runOptions=dict(mode='auto'))))

    def test_confirmed_astra_recovery_after_account_settings_refresh(self):
        selected=self.choose('gpt-6.3-astra')
        opts=dict(model='gpt-6.3-astra',message='Finish the scan',clientRequestId='saved-scan',
                  maxOutputTokens=128000,runOptions=dict(mode='persistent',codeInterpreter=True,saveToPC=True),
                  preferenceRevision=selected['preferenceRevision'])
        endpoint='/api/projects/'+self.cid+'/runs'
        initial=self.client.post(endpoint,headers=self.a,json=opts)
        self.assertEqual(initial.status_code,202,initial.json)
        rid=initial.json['runId']
        self.service.update(rid,status='error',text='The model is ready for export.',key_cipher=None)
        current=self.choose('gpt-6.3-astra')
        self.assertGreater(current['preferenceRevision'],selected['preferenceRevision'])
        # A stale ordinary send must still be rejected.
        stale=self.client.post(endpoint,headers=self.a,json=dict(opts,clientRequestId='stale'))
        self.assertEqual(stale.status_code,409,stale.json)
        rejected=self.recover(rid,preferenceRevision=selected['preferenceRevision'])
        self.assertEqual(rejected.status_code,400,rejected.json)
        accepted=self.recover(rid,message='Use the saved mesh and export the model first.')
        self.assertEqual(accepted.status_code,202,accepted.json)
        self.assertEqual(accepted.json['recoveryOf'],rid)
        self.assertEqual(accepted.json['model'],opts['model'])
        self.assertEqual(accepted.json['maxOutputTokens'],128000)
        self.assertEqual(accepted.json['runOptions'],initial.json['runOptions'])
        self.assertEqual(accepted.json['runId'],self.recover(rid).json['runId'])
        self.assertEqual(current,self.service.local.preferences.get('firebase:alice'))

    def test_explicit_recovery_pins_original_model_and_leaves_other_default_intact(self):
        failed=self.submit().json['runId']
        self.service.update(failed,status='error',key_cipher=None)
        current=self.choose('gpt-6.3-astra')
        accepted=self.recover(failed)
        self.assertEqual(accepted.status_code,202,accepted.json)
        self.assertEqual(accepted.json['model'],'gpt-6-astra')
        self.assertEqual(current,self.service.local.preferences.get('firebase:alice'))

    def test_recovery_refuses_an_inconsistent_local_model_record(self):
        failed=self.submit().json['runId']
        self.service.update(failed,status='error',model='qwen3.8-local',key_cipher=None)
        self.assertEqual(self.recover(failed).status_code,409)
        self.assertFalse(self.service.work_once())

    def test_requires_fresh_approval_auth_and_terminal_hosted_source(self):
        rid = self.submit().json['runId']
        self.assertEqual(self.recover(rid).status_code,409)
        self.service.update(rid,status='error',key_cipher=None)
        for headers in (self.b,self.legacy,{}):
            self.assertIn(self.recover(rid,headers).status_code,(401,403,404))
        self.assertEqual(self.recover('not_a_real_run').status_code,404)
        for changes in [dict(confirmed=False),dict(confirmed=1),dict(confirmed=None),dict(model='custom'),
                        dict(message='a'*4001),dict(message=[]),dict(stagedFiles=[]),dict(previousRunId=rid)]:
            self.assertEqual(self.recover(rid,**changes).status_code,400)
        self.assertEqual(self.recover(rid,clientRequestId='request-venture-0001').status_code,409)
        self.assertFalse(self.service.work_once())
        self.complete(rid)
        self.assertEqual(self.recover(rid).status_code,409)
        self.assertFalse(self.venture.can_recover(dict(status='error',provider='local_llama_cpp')))

    def test_explicit_branch_repairs_an_empty_response_and_is_idempotent_after_restart(self):
        # A legacy failed response without tool calls must still be recoverable from the inputs.
        opts = dict(clientRequestId='first',message='Inspect {{subject}}',maxOutputTokens=128000,
                    model='gpt-6.3-astra',runOptions=dict(mode='persistent',saveToPC=True,
                    codeInterpreter=True,webSearch=True,variables={'subject':'this file'}))
        source = self.client.post('/api/projects/'+self.cid+'/runs',headers=self.a,data={
            'options':json.dumps(opts),'attachments':(io.BytesIO(b'Original bytes'),'original.txt')})
        self.assertEqual(source.status_code,202,source.json)
        rid = source.json['runId']
        failed = self.service.update(rid,status='error',error='server_error',key_cipher=None,
                                     response_id='resp_failed',response_json=json.dumps({
                                         'id':'resp_failed','status':'failed','output':[]}))
        self.assertTrue(failed['canRecover'])
        self.assertFalse(self.service.work_once())
        accepted = self.recover(rid,headers=self.headers('alice'),message='Check page three.')
        self.assertEqual(accepted.status_code,202,accepted.json)
        snap = accepted.json
        self.assertEqual(snap['previousRunId'],rid)
        self.assertEqual(snap['recoveryOf'],rid)
        self.assertFalse(snap['canRecover'])
        self.assertEqual(snap['runOptions'],source.json['runOptions'])
        self.assertEqual(snap['model'],opts['model'])
        self.assertEqual(snap['maxOutputTokens'],128000)
        self.assertIn('Check page three.',snap['message'])
        self.assertNotIn(str(self.root),json.dumps(snap))
        self.assertEqual(self.recover(rid,clientRequestId='another').status_code,409)
        self.service.initialize()
        again = self.recover(rid,message='Check page three.')
        self.assertEqual(again.json['runId'],snap['runId'])
        history = self.client.get(self.path,headers=self.a).json['runs']
        self.assertEqual(len(history),2)
        self.assertEqual(history[0]['error'],'server_error')
        self.assertEqual(history[0]['attachments'][0]['name'],'original.txt')
        self.assertEqual(history[0]['message'],'Inspect this file')
        # Only the accepted recovery may start paid work. Drop the client's
        # acknowledgment again after the response arrives to exercise replay.
        calls = []
        def provider(key,method,path,**params):
            calls.append((method,path))
            if path=='/files':
                with zipfile.ZipFile(params['files']['file'][1]) as archive:
                    self.assertEqual(archive.read('original/original.txt'),b'Original bytes')
                return dict(id='file_input')
            if path=='/containers':
                self.assertEqual(params['json']['file_ids'],['file_input'])
                return dict(id='cntr_new')
            if path=='/containers/cntr_new/files':
                return dict(data=[])
            self.assertEqual(path,'/responses')
            payload = params['json']
            self.assertIn('Inspect this file',json.dumps(payload['input']))
            self.assertIn('Check page three.',json.dumps(payload['input']))
            self.assertNotIn('previous_response_id',payload)
            self.assertIn('cntr_new',json.dumps(payload['tools']))
            return dict(id='resp_new',status='completed',output=[dict(type='message',content=[
                        dict(type='output_text',text='Recovered report')])])
        with patch.object(self.service,'call_json',side_effect=provider), patch.object(self.venture.funding,'prepare_live'):
            self.assertTrue(self.service.work_once())
            replay = self.recover(rid,message='Check page three.')
            self.assertEqual(replay.json['text'],'Recovered report',replay.json)
            self.assertFalse(self.service.work_once())
        self.assertEqual(calls.count(('POST','/responses')),1)

    def test_rebuild_uses_saved_chat_partial_answer_original_and_downloaded_draft(self):
        first = self.submit().json['runId']
        self.complete(first,'resp_prior')
        failed = self.submit('second',previous=first,files=True).json['runId']
        self.retain(self.service.row(failed),[('draft1','draft.txt')])
        self.service.update(failed,status='incomplete',key_cipher=None,response_id='resp_expired',
                            container_id='cntr_expired',text='Here is the unfinished section')
        accepted = self.recover(failed,message='Finish with a table.')
        self.assertEqual(accepted.status_code,202,accepted.json)
        row = self.service.row(accepted.json['runId'])
        originals = {}
        def upload(key,method,path,**kwargs):
            self.assertEqual(method,'POST')
            if path=='/containers':
                return dict(id='cntr_new',status='active')
            self.assertIn(path,('/files','/containers/cntr_new/files'))
            with zipfile.ZipFile(kwargs['files']['file'][1]) as archive:
                for name in archive.namelist():
                    if name.startswith('original/'):
                        originals[name]=archive.read(name)
            return dict(id='file_'+str(len(originals)))
        with patch.object(self.service,'call_json',side_effect=upload):
            payload = self.service.prepare_payload(row,'sk-test-venture')
        self.assertNotIn('previous_response_id',payload)
        self.assertNotIn('cntr_expired',json.dumps(payload))
        self.assertNotIn(str(self.root),json.dumps(payload))
        self.assertIn('Here is the cowling gap inspection report.',json.dumps(payload['input']))
        self.assertIn('Here is the unfinished section',json.dumps(payload['input']))
        self.assertIn('Finish with a table.',json.dumps(payload['input']))
        self.assertEqual(originals,{'original/facts.txt':b'Wing facts and recorded dimensions.',
                                    'original/draft.txt':b'document'})

    def test_checkpoint_fallback_uses_only_visible_text_and_preserves_source(self):
        failed = self.submit().json['runId']
        self.service.update(failed,status='cancelled',key_cipher=None)
        accepted = self.recover(failed)
        self.assertEqual(accepted.status_code,202,accepted.json)
        chain = self.service.lineage(self.service.row(accepted.json['runId']))
        chain[0]['checkpoint_json']=json.dumps(dict(partialText='Saved answer',private='ignore'))
        self.venture.restore_checkpoint(chain)
        self.assertEqual(chain[0]['text'],'Saved answer')
        self.assertEqual(self.service.row(failed)['text'],'')
        chain[0]['text']='Longer complete draft'
        self.venture.restore_checkpoint(chain)
        self.assertEqual(chain[0]['text'],'Longer complete draft')

    def test_legacy_snapshot_fallback(self):
        failed = self.submit().json['runId']
        self.service.update(failed,status='in_progress',text='Visible draft')
        self.service.update(failed,status='error',text='',key_cipher=None)
        accepted = self.recover(failed)
        self.assertEqual(accepted.status_code,202,accepted.json)
        chain = self.service.lineage(self.service.row(accepted.json['runId']))
        chain[0]['checkpoint_json']='{}'
        self.venture.restore_checkpoint(chain)
        self.assertEqual(chain[0]['text'],'Visible draft')

    def test_missing_or_unowned_files_and_deleted_source_cannot_be_replayed(self):
        failed = self.submit(files=True).json['runId']
        self.service.update(failed,status='error',key_cipher=None)
        uploads = json.loads(self.service.row(failed)['inputs_json'])
        path = Path(uploads[0]['path'])
        other = self.root/'different-chat.txt'
        path.rename(other)
        self.assertEqual(self.recover(failed).status_code,409)
        uploads[0]['path']=str(other)
        with server.connect_db() as db:
            db.execute('UPDATE project_runs SET inputs_json=? WHERE id=?',(json.dumps(uploads),failed))
        self.assertEqual(self.recover(failed).status_code,409)
        self.assertEqual(self.client.delete(self.path,headers=self.a).status_code,200)
        self.assertEqual(self.recover(failed).status_code,404)
        self.assertFalse(self.service.work_once())

    def test_changed_generated_file_stops_before_any_paid_submission(self):
        failed = self.submit().json['runId']
        self.retain(self.service.row(failed),[('copy','report.txt')])
        self.service.update(failed,status='error',key_cipher=None)
        accepted = self.recover(failed)
        self.assertEqual(accepted.status_code,202,accepted.json)
        with self.service.db() as db:
            path = db.execute('SELECT path FROM run_artifacts WHERE run_id=?',(failed,)).fetchone()[0]
        Path(path).write_bytes(b'modified')  # Same size as the original b'document'.
        with patch.object(self.service,'call_json') as api:
            self.assertTrue(self.service.work_once())
        api.assert_not_called()
        result = self.service.snapshot(accepted.json['runId'])
        self.assertEqual(result['status'],'error')
        self.assertIn('backed-up file changed',result['error'])

    def test_large_saved_draft_ranges_limited_to_recovered_branch(self):
        failed = self.submit().json['runId']
        self.retain(self.service.row(failed),[('copy','report.txt')])
        self.service.update(failed,status='error',key_cipher=None)
        other = self.submit('unrelated').json['runId']
        self.retain(self.service.row(other),[('different','other.txt')])
        self.complete(other)
        accepted = self.recover(failed)
        self.assertEqual(accepted.status_code,202,accepted.json)
        row = self.service.row(accepted.json['runId'])
        with patch.object(venture_parts,'INLINE_BYTES',4):
            files = venture_parts.large_inputs(self.service,row)
            self.assertEqual([file['name'] for file in files.values()],['report.txt'])
            call = dict(name='venture_parts',arguments=json.dumps(dict(handle=next(iter(files)),
                        ranges=[dict(index=-1,offset=3,bytes=3)])))
            def receive(key,method,path,**kwargs):
                with zipfile.ZipFile(kwargs['files']['file'][1]) as archive:
                    self.assertEqual(archive.read('range-01.bin'),b'ume')
                return dict(id='range_1')
            with patch.object(self.service,'call_json',side_effect=receive):
                result,_ = venture_parts.execute_parts(self.service,row,call,'sk-test-venture')
                self.assertTrue(result['transferred'])
            self.assertEqual(venture_parts.large_inputs(self.service,self.service.row(other)),{})


if __name__ == '__main__':
    unittest.main()
