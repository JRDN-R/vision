"""Offline cross-app boundaries, durable queue, revisions, and outbox retries."""
import base64
import io
import time
from datetime import datetime
from unittest.mock import patch
import unittest
from PIL import Image
import server
from firebase_auth import InvalidIdentity
from media_share import MAX_UPLOAD_BYTES, field
from title_eyes import MAX_BYTES, MEDIA_RETRY_DELAYS, PROMPT, MEDIA_RETRY_PROMPT, prepare_image
from local_runtime import LocalFailure
import test_title_eyes as title_tests

class MediaShareTests(unittest.TestCase):
    setUp=title_tests.TitleEyesTests.setUp
    tearDown=title_tests.TitleEyesTests.tearDown
    fake=title_tests.TitleEyesTests.fake
    work=title_tests.TitleEyesTests.work
    def request(self,method,path,**kw):
        with patch.object(server.media_share.identity,'verify',return_value={'sub':'uploader'}):
            return getattr(self.client,method)('/api/media-share/'+path,headers={'Authorization':'Bearer test','Origin':'https://firstupc.github.io'},**kw)
    def upload(self,rid='upload-test-1',prior=None):
        out=io.BytesIO();Image.new('RGB',(160,90),'navy').save(out,'PNG')
        data={'requestId':rid,'image':(io.BytesIO(out.getvalue()),'slide.png')}
        if prior:data['revision']=str(prior['revision'])
        return self.request('post','drops'+('/'+prior['id'] if prior else ''),data=data)
    def sync(self):
        with patch.object(server.media_share.publisher,'publish') as publish:
            server.media_share.sync_once();return publish
    def test_scoped_auth_and_cors(self):
        with patch.object(server.media_share.identity,'verify',side_effect=InvalidIdentity):
            self.assertEqual(self.client.get('/api/media-share/changes').status_code,401)
        result=self.request('get','changes?wait=0')
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.headers['Access-Control-Allow-Origin'],'https://firstupc.github.io')
        self.assertEqual(self.client.get('/api/media-share/changes',headers={'Origin':'https://evil.example'}).status_code,403)
        # A media identity is never accepted by Vision's normal verifier.
        with patch.object(server.media_share.identity,'verify',return_value={'sub':'uploader'}):
            self.assertIn(self.client.get('/api/title-eyes/standby',headers={'Authorization':'Bearer test','Origin':'https://firstupc.github.io'}).status_code,(401,403))
    def test_50mb_media_limit_preserves_10mb_title_eyes_limit(self):
        self.assertEqual(MAX_UPLOAD_BYTES, 50 * 1024 * 1024)
        self.assertEqual(MAX_BYTES, 10 * 1024 * 1024)
        out=io.BytesIO();Image.new('RGB',(160,90),'navy').save(out,'PNG')
        raw=out.getvalue()
        image=raw+b'\0'*(MAX_BYTES+1-len(raw))
        with self.assertRaisesRegex(ValueError,'10 MB'):
            prepare_image(image)
        # MediaShare's route-specific cap must override the server-wide default.
        with patch.dict(server.app.config, {'MAX_CONTENT_LENGTH': 5*1024*1024}):
            result=self.request('post','drops',data={'requestId':'large-slide-1','image':(io.BytesIO(image),'slide.png')})
        self.assertEqual(result.status_code,202,result.json)
        # Test the same size check with a reduced cap, without allocating 50 MB.
        with patch('media_share.MAX_UPLOAD_BYTES',len(raw)-1):
            rejected=self.request('post','drops',data={'requestId':'large-slide-2','image':(io.BytesIO(raw),'slide.png')})
        self.assertEqual(rejected.status_code,400,rejected.json)

    def test_drop_reports_real_readiness_without_private_model_details(self):
        self.store.now=lambda:datetime(2026,10,22,19)
        with patch('title_eyes_standby.obs_active',return_value=True):
            row=self.upload().json
            self.assertFalse(row['worker']['ready'])
            self.assertTrue(row['worker']['obsActive'])
            self.assertEqual(row['worker']['timezone'],'America/New_York')
            self.fake('{"title":"HELLO","uncertain":false}');self.work();self.sync()
            worker=self.request('get','drops/'+row['id']).json['worker']
            self.assertTrue(worker['loaded']);self.assertTrue(worker['ready'])
            self.assertEqual(worker['loadsSinceRestart'],1)
            self.assertEqual(set(worker),{'loaded','ready','scheduled','temporaryWarmup',
                'temporaryWarmupEndsLocal','phase','loadsSinceRestart','obsActive','warmReason','timezone'})
            self.store.standby.phase='Loading model'
            worker=self.request('get','drops/'+row['id']).json['worker']
            self.assertFalse(worker['loaded']);self.assertFalse(worker['ready'])
            self.store.standby.phase='Ready'
            with patch.object(self.store.standby.runtime,'process',create=True) as process:
                process.poll.return_value=1
                self.assertFalse(self.request('get','drops/'+row['id']).json['worker']['ready'])

    def test_browser_exit_and_restart_do_not_stop_title_or_publication(self):
        response=self.upload();self.assertEqual(response.status_code,202,response.json);row=response.json
        self.assertEqual(self.upload().json['id'],row['id'])
        self.assertEqual(self.request('get','requests/upload-test-1').json['id'],row['id'])
        self.store.initialize();server.media_share.initialize()
        self.fake('{"title":"THE COST OF A WEDDING","uncertain":false}');self.work();self.sync()
        got=self.request('get','drops/'+row['id']).json
        self.assertEqual(got['title'],'The Cost of a Wedding');self.assertTrue(got['published'])
        with server.connect_db() as db:self.assertIsNone(db.execute('SELECT image FROM media_share_drops').fetchone()[0])
    def test_text_free_artwork_publishes_a_blank_auto_title(self):
        row=self.upload('text-free-artwork').json
        # Simulate a hallucinated scene label alongside a zero-text finding.
        self.fake('{"hasVisibleText":false,"title":"Low Poly","uncertain":false}')
        self.work()
        published=self.sync()
        result=self.request('get','drops/'+row['id']).json
        self.assertEqual(result['titleStatus'],'complete')
        self.assertIsNone(result['title'])
        self.assertFalse(result['uncertain'])
        self.assertTrue(result['published'])
        self.assertIsNone(published.call_args.args[0]['title'])

    def test_decorative_but_visible_letters_retain_the_title(self):
        row=self.upload('decorative-title').json
        self.fake('{"hasVisibleText":true,"title":"HERE COMES ESAU","uncertain":false}')
        self.work()
        published=self.sync()
        result=self.request('get','drops/'+row['id']).json
        self.assertEqual(result['title'],'Here Comes Esau')
        self.assertEqual(published.call_args.args[0]['title'],result['title'])

    def test_title_lock_manual_revision_and_replacement(self):
        row=self.upload().json;url='drops/'+row['id']
        self.assertEqual(self.request('patch',url,json={'revision':row['revision'],'title':'Early'}).status_code,409)
        self.fake('{"title":"HELLO","uncertain":false}');self.work();self.sync();row=self.request('get',url).json
        edited=self.request('patch',url,json={'revision':row['revision'],'title':'When Methuselah is Gone'}).json
        self.assertEqual(edited['title'],'When Methuselah is Gone')
        self.assertEqual(self.request('patch',url,json={'revision':row['revision'],'title':'Stale'}).status_code,409)
        self.sync();self.assertEqual(self.request('get',url).json['title'],'When Methuselah is Gone')
        replaced=self.upload('upload-test-2',edited);self.assertEqual(replaced.status_code,202,replaced.json)
        self.assertNotEqual(replaced.json['imageKey'],edited['imageKey']);self.assertIsNone(replaced.json['title'])
        self.sync();self.assertIsNone(self.request('get',url).json['title'])
    def test_off_day_loads_on_demand_unloads_and_publish_retries(self):
        self.store.now=lambda:datetime(2026,10,26,12)
        self.assertFalse(self.work());self.assertIsNone(self.store.standby.runtime)
        row=self.upload().json;self.sync()
        self.fake('{"title":"WEDNESDAY","uncertain":false}');self.work()
        with patch.object(server.media_share.publisher,'publish',side_effect=OSError('offline')):server.media_share.sync_once()
        self.assertFalse(self.work());self.assertIsNone(self.store.standby.runtime)
        got=self.request('get','drops/'+row['id']).json
        self.assertEqual(got['title'],'Wednesday');self.assertFalse(got['published']);self.assertTrue(got['publishError'])
        self.assertNotIn('Off today',got['phase'])
        with server.connect_db() as db:db.execute('UPDATE media_share_drops SET retry_at=0')
        self.sync();self.assertTrue(self.request('get','drops/'+row['id']).json['published'])
    def due(self,job):
        with server.connect_db() as db:
            db.execute("UPDATE title_eyes_jobs SET retry_at=0 WHERE id=?",(job,))

    def test_upgrade_keeps_preexisting_scan(self):
        ident=self.upload().json['id']
        job=server.media_share.row(ident)['job']
        with server.connect_db() as db:
            db.execute("ALTER TABLE title_eyes_jobs DROP COLUMN retry_at")
            db.execute("ALTER TABLE title_eyes_jobs DROP COLUMN retry_count")
            db.execute("UPDATE title_eyes_jobs SET status='processing'")
        self.store.initialize()
        restored=self.store.row(job)
        self.assertEqual((restored['retry_count'],restored['retry_at'],restored['status']),(0,0,'queued'))
        self.assertIsNotNone(restored['image'])

    def test_retry_after_publishing_and_restarting_needs_no_browser(self):
        self.store.now=lambda:datetime(2026,10,26,12)
        ident=self.upload().json['id']
        job=server.media_share.row(ident)['job']
        self.sync()
        self.assertIsNone(server.media_share.row(ident)['image'])
        with patch.object(self.store.standby,'ensure',side_effect=LocalFailure('Worker unavailable')):
            self.work()
        attempt=self.store.row(job)
        self.assertIsNotNone(attempt['image'])
        self.assertEqual((attempt['status'],attempt['retry_count']),('queued',1))
        self.assertFalse(self.work())
        self.store.initialize();server.media_share.initialize()
        self.assertEqual(self.store.row(job)['retry_at'],attempt['retry_at'])
        # A waiting retry should not prevent a new slide from being scanned.
        later=self.upload('another-upload').json['id']
        self.fake('{"title":"LATER SLIDE","uncertain":false}')
        self.work();self.sync()
        self.assertEqual(server.media_share.row(later)['title'],'Later Slide')
        self.assertTrue(server.media_share.public(server.media_share.row(ident))['titleRetrying'])
        self.due(job)
        with server.connect_db() as db:
            db.execute("UPDATE title_eyes_jobs SET status='processing' WHERE id=?",(job,))
        self.sync()
        self.store.initialize();server.media_share.initialize()
        self.fake('{"title":"THE CHRISTMAS STORY","uncertain":false}')
        self.work();published=self.sync()
        self.assertEqual(published.call_args.args[0]['id'],ident)
        self.assertEqual(published.call_args.args[0]['title'],'The Christmas Story')
        self.assertIsNone(self.store.row(job)['image'])
        self.assertTrue(self.request('get','drops/'+ident).json['published'])

    def test_compact_retry_and_cleanup_failure_cannot_strand_scan(self):
        self.assertLessEqual(max(len(PROMPT),len(MEDIA_RETRY_PROMPT)),2000)
        ident=self.upload().json['id']
        job=server.media_share.row(ident)['job']
        with patch.object(self.store,'runtime_factory') as runtime:
            runtime.return_value.inspect.side_effect=['malformed',OSError('worker exited')]
            runtime.return_value.__exit__.side_effect=OSError('cleanup failed')
            with self.assertLogs(server.app.logger,level='WARNING'):self.work()
            self.assertEqual(runtime.return_value.inspect.call_args.args[1],MEDIA_RETRY_PROMPT)
        pending=self.store.row(job)
        self.assertEqual((pending['status'],pending['retry_count']),('queued',1))
        self.assertIsNotNone(pending['image'])
        replaced=self.upload('replace-pending',self.request('get','drops/'+ident).json).json
        self.assertIsNone(self.store.row(job))
        self.store.record_failure(pending,RuntimeError())
        self.assertIsNone(self.store.row(job))
        self.fake('{"title":"REPLACEMENT","uncertain":false}');self.work();self.sync()
        self.assertEqual(self.request('get','drops/'+replaced['id']).json['title'],'Replacement')

    def test_off_day_failed_model_stops_after_bounded_retries(self):
        self.store.now=lambda:datetime(2026,10,26,12)
        row=self.upload().json
        job=server.media_share.row(row['id'])['job']
        self.fake('not valid title JSON')
        for index,delay in enumerate(MEDIA_RETRY_DELAYS,1):
            start=time.time()
            self.work();self.sync()
            attempt=self.store.row(job)
            self.assertEqual(attempt['retry_count'],index)
            self.assertGreaterEqual(attempt['retry_at'],start+delay)
            self.assertEqual(attempt['status'],'queued')
            self.assertIsNotNone(attempt['image'])
            self.assertFalse(self.work())
            self.due(job)
        self.work();self.sync()
        self.assertEqual(self.request('get','drops/'+row['id']).json['titleStatus'],'error')
        self.assertIsNone(self.store.row(job)['image'])
        self.assertFalse(self.work());self.assertIsNone(self.store.standby.runtime)

    def failed_history_slide(self):
        ident=self.upload().json['id']
        saved=server.media_share.row(ident)
        with server.connect_db() as db:
            db.execute("UPDATE media_share_drops SET text='Notes',available_starting_date='2026-10-25',target_service_period='pm'")
            db.execute("UPDATE title_eyes_jobs SET status='error',image=NULL")
        self.sync()
        current=self.request('get','drops/'+ident).json
        self.assertTrue(current['canRetryTitle'])
        payload={'revision':current['revision'],'imageKey':current['imageKey']}
        part=dict(kind='chunk',key=saved['image_key'],index=0,
                  data='data:image/jpeg;base64,'+base64.b64encode(saved['image']).decode())
        return saved,payload,part

    def test_retry_saved_slide_keeps_service_order_notes_and_receipt(self):
        saved,payload,part=self.failed_history_slide()
        path='drops/'+saved['id']+'/retry-title'
        with patch('media_share.requests.get') as get:
            get.return_value.__enter__.return_value.json.return_value=field(part)['mapValue']
            accepted=self.request('post',path,json=payload)
            self.assertEqual(accepted.status_code,202,accepted.json)
            self.assertEqual(self.request('post',path,json=payload).status_code,409)
            get.assert_called_once()
            self.assertTrue(get.call_args.args[0].endswith('chunk_'+saved['image_key']+'_0'))
        self.store.initialize();server.media_share.initialize()
        self.fake('{"title":"RECOVERED","uncertain":false}');self.work();self.sync()
        result=self.request('get','requests/upload-test-1').json
        self.assertEqual(result['title'],'Recovered')
        self.assertEqual((result['text'],result['availableStartingDate'],result['targetServicePeriod']),('Notes','2026-10-25','pm'))
        current=server.media_share.row(saved['id'])
        for k in ('id','image_key','created','image_revision','request_id'):self.assertEqual(current[k],saved[k])
        with server.connect_db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM media_share_drops").fetchone()[0],1)
        self.assertFalse(result['canRetryTitle'])
        self.assertEqual(self.request('post',path,json={**payload,'revision':result['revision']}).status_code,409)

    def test_retry_rejects_wrong_content_and_an_image_changed_during_read(self):
        saved,payload,part=self.failed_history_slide()
        path='drops/'+saved['id']+'/retry-title'
        with patch('media_share.requests.get') as get:
            self.assertEqual(self.request('post',path,json={**payload,'imageKey':'stale'}).status_code,409)
            get.assert_not_called()
            get.return_value.__enter__.return_value.json.return_value=field({**part,'key':'different'})['mapValue']
            self.assertEqual(self.request('post',path,json=payload).status_code,503)
            def replace():
                with server.connect_db() as db:
                    db.execute("UPDATE media_share_drops SET image_key='replaced',revision=revision+1")
                return field(part)['mapValue']
            get.return_value.__enter__.return_value.json.side_effect=replace
            self.assertEqual(self.request('post',path,json=payload).status_code,409)
        self.assertFalse(self.store.pending_titles())

    def test_delete_cancels_pending_work_and_emits_change(self):
        before=self.request('get','changes?wait=0').json['sequence'];row=self.upload().json
        self.assertNotEqual(before,self.request('get','changes?wait=0').json['sequence'])
        result=self.request('delete','drops/'+row['id'],json={'revision':row['revision']})
        self.assertEqual(result.status_code,200);self.assertEqual(self.request('get','drops/'+row['id']).status_code,404)
        with server.connect_db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM title_eyes_jobs').fetchone()[0],0)
        publish=self.sync();self.assertTrue(publish.call_args.args[0]['deleted'])

if __name__=='__main__':unittest.main()
