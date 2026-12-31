"""Offline recovery packaging with real account isolation and mock uploads."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile

import sessions
import test_venture
from venture import disk_name
import venture_files


class RecoveryPackTests(unittest.TestCase):
    setUpClass = classmethod(test_venture.VentureTests.setUpClass.__func__)
    token = test_venture.VentureTests.token
    headers = test_venture.VentureTests.headers
    tearDown = test_venture.VentureTests.tearDown
    submit = test_venture.VentureTests.submit

    def setUp(self):
        test_venture.VentureTests.setUp(self)
        self.enterContext(patch.object(sessions.requests,'request',side_effect=AssertionError('Offline only')))
        self.root_dir=self.venture.root(self.cid)
        self.enterContext(patch.object(venture_files,'RECOVERY_BYTES',110*1024))

    def source(self,count):
        rid=self.submit(files=True).json['runId']
        folder=self.root_dir/'generated'/rid
        folder.mkdir(parents=True,exist_ok=True)
        self.files=[]
        with self.venture.db() as db:
            for i in range(count):
                aid=f'{i:032x}'
                name=['../image.png','same.txt','same.txt','not-an-archive.zip','file.py'][i%5]
                content=bytes([i%256])*3100
                path=folder/(aid+'-'+disk_name(name))
                path.write_bytes(content)
                sha=hashlib.sha256(content).hexdigest()
                db.execute('''INSERT INTO run_artifacts(id,run_id,container_id,file_id,name,mime,size,path,backup_sha256)
                              VALUES(?,?,?,?,?,?,?,?,?)''',
                           (aid,rid,'cntr_previous','file_'+aid,name,'application/octet-stream',len(content),str(path),sha))
                self.files.append(dict(name=name,size=len(content),path=str(path),backupSHA256=sha))
        self.service.update(rid,status='error',key_cipher=None)
        reply=self.client.post(self.path+'/runs/'+rid+'/recover',headers=self.a,
                               json=dict(clientRequestId='recover-packs',confirmed=True))
        self.assertEqual(reply.status_code,202,reply.json)
        return self.service.row(reply.json['runId'])

    def test_129_drafts_and_original_separate_verified_no_extraction(self):
        row=self.source(129)
        packs=[];entries=set();hashes=[];originals=[]
        def upload(key,method,path,**kwargs):
            self.assertEqual((method,path),('POST','/files'))
            name,stream,_=kwargs['files']['file']
            with zipfile.ZipFile(stream) as archive:
                if name.startswith('saved-work-'):
                    packs.append(name)
                    manifest=json.loads(archive.read('MANIFEST.json'))
                    self.assertNotIn(str(self.root),json.dumps(manifest))
                    self.assertEqual(len(manifest['files'])+1,len(archive.namelist()))
                    self.assertLessEqual(sum(f['bytes'] for f in manifest['files']),venture_files.RECOVERY_BYTES)
                    for f in manifest['files']:
                        self.assertRegex(f['path'],r'^drafts/[0-9]{6}-[a-zA-Z0-9._-]+$')
                        self.assertNotIn(f['path'],entries)
                        entries.add(f['path'])
                        data=archive.read(f['path'])
                        self.assertEqual(len(data),f['bytes'])
                        self.assertEqual(hashlib.sha256(data).hexdigest(),f['sha256'])
                        hashes.append(f['sha256'])
                else:
                    originals.append(archive.read('original/facts.txt'))
            return dict(id=f'file_{len(packs)+len(originals)}')
        with patch.object(self.service,'call_json',side_effect=upload):
            payload=self.service.prepare_payload(row,'fake')
        self.assertEqual(len(packs),4)
        self.assertEqual(originals,[b'Wing facts and recorded dimensions.'])
        self.assertCountEqual(hashes,[f['backupSHA256'] for f in self.files])
        self.assertEqual(len(payload['tools'][0]['container']['file_ids']),5)
        self.assertIn('MANIFEST.json',json.dumps(payload['input']))
        self.assertNotIn(str(self.root),json.dumps(payload))
        self.assertFalse(list((self.root_dir/'prepared').glob('recovery-*')))

    def test_retries_recheck_hash_and_cleanup_is_scoped(self):
        row=self.source(38)
        sibling=self.root_dir/'prepared'/'recovery-unrelated'
        sibling.mkdir(parents=True,exist_ok=True)
        with patch.object(self.service,'call_json',side_effect=sessions.UpstreamFailure('Offline')):
            with self.assertRaises(sessions.UpstreamFailure):
                self.service.prepare_payload(row,'fake')
        self.assertEqual(list(sibling.parent.glob('recovery-*')),[sibling])
        changed=Path(self.files[-1]['path'])
        changed.write_bytes(b'x'*3100)
        with patch.object(self.service,'call_json') as calls:
            with self.assertRaisesRegex(sessions.UpstreamFailure,'backed-up file changed'):
                self.service.prepare_payload(row,'fake')
            calls.assert_not_called()
        self.assertEqual(list(sibling.parent.glob('recovery-*')),[sibling])
        self.assertTrue(changed.is_file())

    def test_only_large_recoveries_batch_and_only_small_verified_drafts(self):
        row=self.source(17)
        prep=venture_files.Preparation(self.venture)
        ordinary=dict(row,venture_recovery_of=None)
        one=dict(source='example',visuals=[],notes=[],name='raw.zip',originalName='raw.txt')
        with patch.object(prep,'one',return_value=one) as normal:
            prep.prepare(ordinary,self.files)
            self.assertEqual(normal.call_count,17)
            normal.reset_mock()
            prep.prepare(row,self.files[:16])
            self.assertEqual(normal.call_count,16)
            normal.reset_mock()
            large=dict(self.files[0],path='large',size=129*1024**2)
            legacy=dict(self.files[1],path='legacy',backupSHA256=None)
            result,_,_=prep.prepare(row,self.files+[self.files[1],large,legacy])
            try:
                self.assertEqual([call.args[-1] for call in normal.call_args_list],[large,legacy])
                with zipfile.ZipFile(result[-1]['path']) as archive:
                    self.assertEqual(len(json.loads(archive.read('MANIFEST.json'))['files']),17)
            finally:
                result[-1]['_recovery_tmp'].cleanup()


if __name__=='__main__':
    unittest.main()
