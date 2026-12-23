"""No device, network, real weights or server. Exercise the product boundaries."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock,patch

from agent import gguf,managed,pinned,model_store
from agent.execution import ExecutionDisabled
from agent.ide.stdio import Task
from agent.providers import Profile


class Local(unittest.TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(TemporaryDirectory()))
        self.gpu=dict(gpu='RTX 5090',free=29100,available=14440)
        self.spec=dict(name='gpu',model='demo',endpoint='http://127.0.0.1:8080/v1/chat/completions')
        self.rows=pinned.FILES

    def test_locked(self):
        with patch.dict('os.environ',QAGENT_CPU_ONLY='1'), patch('socket.socket',side_effect=AssertionError), \
                patch('subprocess.Popen',side_effect=AssertionError):
            for fn,args in [(managed.hardware,()),(pinned.download,(self.rows[0],0)),
                            (managed.Managed().start,(None,None)),(pinned.manage,(self.tmp,'status',None))]:
                with self.assertRaises(ExecutionDisabled):
                    fn(*args)

    def test_recommend(self):
        weight=pinned.MODEL_DOC['total']
        advise=lambda r,n=weight,p=True:managed.recommendation(r,n,p,16384)['offload']
        self.assertEqual(advise(self.gpu),99)
        self.assertIsNone(advise(dict(self.gpu,free=100)))
        self.assertNotEqual(advise(dict(self.gpu,gpu='other')),99)
        self.assertIsNone(advise(dict(self.gpu,gpu=None,free=0),weight,False))
        self.assertEqual(advise(dict(self.gpu,gpu=None,free=0),2**30,False),0)
        self.assertGreater(Profile.parse(self.spec).offload,0)
        self.assertEqual(Profile.parse(dict(self.spec,name='cpu')).offload,0)

    def test_content_store(self):
        with patch.object(pinned,'hub',return_value=self.tmp):
            f=self.rows[0]
            p=pinned.snapshot(f)
            p.parent.mkdir(parents=True)
            blob=p.parents[3]/'blobs'/f['sha256']
            blob.parent.mkdir()
            actual=self.tmp/'blobs'/'bb'/('b'*64)
            actual.parent.mkdir(parents=True)
            actual.write_bytes(b'GGUF')
            blob.symlink_to('../../blobs/bb/'+actual.name)
            p.symlink_to('../../../blobs/'+blob.name)
            self.assertTrue(pinned.trusted_link(p,f['sha256']))
            self.assertFalse(pinned.trusted_link(p,'a'*64))
            blob.unlink()
            blob.symlink_to(actual.parent.parent.parent/'outside')
            (self.tmp/'outside').write_bytes(b'GGUF')
            self.assertFalse(pinned.trusted_link(p,f['sha256']))
            self.assertIsNone(pinned.cached())

    def test_corruption_and_missing(self):
        paths=[self.tmp/f['name'] for f in self.rows]
        row=pinned.describe(paths,'test')
        paths[0].write_bytes(b'GGUF1')
        with self.assertRaises(ValueError):gguf.parts(row)
        paths[1].write_bytes(b'GGUF2')
        with self.assertRaisesRegex(ValueError,'무결성'):gguf.verify(gguf.parts(row))
        row['shards'][0]['path']=str(paths[0])
        with self.assertRaisesRegex(ValueError,'누락'):gguf.parts(row)

    def test_non_gguf_adapter(self):
        with self.assertRaises(ValueError):
            gguf.parts({'path':str(self.tmp/'adapter_model.bin'),'sha256':'a'*64})

    def test_model_manifest_and_range(self):
        item=self.rows[0]
        self.assertIn('UD-Q4_K_XL/',pinned.remote(item))
        with self.assertRaises(ValueError):pinned.remote(dict(item,sha256='b'*64))
        size=item['size']
        head={'Content-Range':f'bytes 7-{size-1}/{size}','Content-Length':str(size-7)}
        r=SimpleNamespace(status=206,getheader=head.get)
        pinned.check_range(r,7,item)
        with self.assertRaises(ValueError):pinned.check_range(r,8,item)
        r.status=200
        with self.assertRaises(ValueError):pinned.check_range(r,7,item)

    def test_guard_rejects_busy_state(self):
        with patch.object(managed,'query',return_value='500'),patch.object(managed,'hardware',return_value=self.gpu):
            with self.assertRaisesRegex(ValueError,'점유'):managed.guard(True)

    def test_port_occupied(self):
        with patch.object(managed.socket,'socket') as factory:
            factory.return_value.__enter__.return_value.bind.side_effect=OSError
            with self.assertRaisesRegex(ValueError,'8080'):managed.check_port()

    def test_confirm_requires_host_and_exact_nonce(self):
        with self.assertRaisesRegex(ValueError,'승인'):Task({},lambda x:None).confirm_local('localAction',{})
        def respond(e):
            data=dict(e['binding'],credential='approved')
            t.grant(dict(data,nonce='changed'))
            self.assertFalse(t.decision.is_set())
            t.grant(data)
        t=Task(dict(request='r',session='s',project='p'),respond,True)
        t.confirm_local('localAction',{'action':'start'})
        self.assertIsNone(t.transfer_id)
        self.assertIsNone(t.credential)

    def test_mock_lifecycle(self):
        m=managed.Managed()
        with patch.object(m,'get') as get:
            self.assertFalse(m.ready())
            get.assert_not_called()
            m.child=MagicMock()
            child=m.child
            child.poll.return_value=None
            m.path='/opt/example.gguf'
            m.model='demo'
            get.side_effect=lambda key:{'/health':{'status':'ok'},'/v1/models':{'data':[{'id':'demo'}]},
                                         '/props':{'model_path':m.path}}[key]
            self.assertTrue(m.ready())
            m.model='bad'
            with self.assertRaisesRegex(RuntimeError,'불일치'):m.ready()
            m.stop()
            child.terminate.assert_called_once()
            m.stop()
            child.terminate.assert_called_once()
            child.poll.return_value=1
            m.child=child
            m.stop()
            child.terminate.assert_called_once()
        self.assertIn('메모리 부족',managed.error_message('CUDA out of memory'))

    def test_pinned_receiver_without_network(self):
        # Substitute small in-memory shards at the manifest boundary. No model service.
        doc=deepcopy(pinned.MODEL_DOC)
        pieces=[b'GGUF-one',b'GGUF-two']
        for f,data in zip(doc['files'],pieces):
            f.update(size=len(data),sha256=hashlib.sha256(data).hexdigest())
        doc['total']=sum(map(len,pieces))
        calls=[]
        def get(item,n):
            calls.append((item['name'],n))
            data=pieces[doc['files'].index(item)]
            return doc['revision'],n,len(data),[data[n:]]
        def progress(done,total):
            if done==len(pieces[0]):raise InterruptedError
        with patch('agent.execution.require_execution'),patch.object(pinned,'PIN',pinned.validate(doc)):
            with self.assertRaisesRegex(ValueError,'명세'):
                model_store.bundle(self.tmp,dict(doc,revision='other'),'install',get)
            with self.assertRaises(InterruptedError):model_store.bundle(self.tmp,doc,'install',get,progress)
            row=model_store.bundle(self.tmp,doc,'resume',get)
            self.assertTrue(row['active'])
            self.assertEqual(len(calls),2)
            files=[next(self.tmp.rglob(f['name'])) for f in doc['files']]
            gguf.verify(gguf.parts(dict(path=str(files[0]),sha256=doc['files'][0]['sha256'],
                shards=[dict(path=str(files[1]),sha256=doc['files'][1]['sha256'])])))
            model_store.bundle(self.tmp,doc,'install',get)
            self.assertEqual(len(calls),2)
            files[1].write_bytes(b'bad')
            self.assertTrue(model_store.bundle(self.tmp,doc,'retry',get)['active'])
            self.assertEqual(len(calls),3)
            self.assertTrue(list(self.tmp.rglob('.rejected-*')))
            model_store.bundle(self.tmp,doc,'remove')
            self.assertFalse(any(p.exists() for p in files))
