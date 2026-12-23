"""Synthetic ranges only. No sockets, backend discovery or GGUF data."""
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agent.model_catalog import catalog, validate
from agent import model_store as store


def fixture(version='1.0.0'):
    chunks=[b'alpha',b'bravo!',b'charlie']
    files=[dict(name=f'trial-{i:05}-of-00003.gguf',size=len(b),sha256=sha256(b).hexdigest())
           for i,b in enumerate(chunks,1)]
    return dict(schema=1,kind='synthetic',id='trial',profile='high',version=version,revision='build'+version[0],
                license='LicenseRef-TestOnly',backends={'mock':'test1'},format='GGUF',
                total=sum(map(len,chunks)),files=files),dict(zip((f['name'] for f in files),chunks))


class Catalog(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.doc,self.data=fixture()
        self.calls=[]
        self.folder=self.base/store.FOLDER/'set-trial'/'1.0.0'

    def ranges(self,item,offset):
        key=item['name']
        self.calls.append((key,offset))
        body=self.data[key]
        return self.doc['revision'],offset,len(body),[p for p in (body[offset:offset+2],body[offset+2:]) if p]

    def act(self,op,**kwargs):
        return store.bundle(self.base,self.doc,op,kwargs.pop('request',self.ranges),**kwargs)

    def test_registry(self):
        index=catalog(self.doc,fixture('2.0.0')[0])
        self.assertEqual(index['profiles'],{'high':'simulation-only','low':'disabled'})
        self.assertEqual(index['published'],[])
        self.assertEqual(index['fixtures']['trial']['1.0.0']['manifest_sha256'],validate(self.doc))
        self.assertEqual(store.manage(self.base,'review','status')['catalog'],catalog())
        with self.assertRaises(ValueError):catalog(self.doc,self.doc)
        for change in [dict(kind='model'),dict(profile='low'),dict(available=True),dict(backends={}),
                       dict(license=''),dict(total=1),dict(version='../x'),dict(id='.'),dict(revision='x/y')]:
            with self.assertRaises(ValueError):catalog({**self.doc,**change})
        self.assertFalse(self.calls)

    def test_order_size_and_names(self):
        for change in [dict(name='../temp'),dict(name=self.doc['files'][0]['name']),dict(size=False),
                       dict(sha256='0'),dict(url='test')]:
            doc=deepcopy(self.doc)
            doc['files'][1].update(change)
            with self.assertRaises(ValueError):validate(doc)
        self.doc['files'].pop()
        with self.assertRaises(ValueError):self.act('install')

    def test_restart_and_aggregate_progress(self):
        progress=[]
        def stop(n,total):
            progress.append(n)
            if n==7:raise InterruptedError
        with self.assertRaises(InterruptedError):self.act('install',progress=stop)
        self.assertEqual(self.act('status')['done'],7)
        self.calls.clear()
        result=self.act('resume',progress=lambda n,total:progress.append(n))
        self.assertTrue(result['active'])
        self.assertEqual(self.calls,[(list(self.data)[1],2),(list(self.data)[2],0)])
        self.assertEqual(progress,[2,5,7,9,11,13,18])
        self.calls.clear()
        self.assertTrue(self.act('install')['active'])
        self.assertEqual(self.calls,[])

    def test_version_switch_and_removal(self):
        self.act('install')
        v1=self.doc
        self.doc=fixture('2.0.0')[0]
        with self.assertRaisesRegex(ValueError,'범위'):
            self.act('install',request=lambda i,n:('build1',0,5,[b'alpha']))
        self.assertTrue(store.bundle(self.base,v1,'status')['active'])
        self.assertTrue(self.act('install')['active'])
        self.assertEqual(store.bundle(self.base,v1,'status')['status'],'verified')
        self.assertEqual(store.bundle(self.base,v1,'remove')['status'],'empty')
        self.assertTrue(self.act('status')['active'])
        self.assertEqual(self.act('remove')['status'],'empty')
        self.assertFalse(self.act('status')['active'])

    def test_missing_and_quarantine(self):
        self.act('install')
        own=self.folder/'untouched'
        own.write_bytes(b'private')
        dest=lambda n:self.folder/str(n)/('high-'+self.doc['files'][n-1]['sha256'])
        dest(2).unlink()
        self.assertEqual(self.act('status')['status'],'missing')
        self.calls.clear()
        self.assertTrue(self.act('resume')['active'])
        self.assertEqual(len(self.calls),1)
        dest(3).write_bytes(b'garbage')
        self.assertFalse(self.act('status')['active'])
        with self.assertRaises(ValueError):self.act('install')
        self.assertTrue(self.act('retry')['active'])
        self.assertEqual(next((self.folder/'3').glob('.rejected-*/high-*')).read_bytes(),b'garbage')
        self.act('remove')
        self.assertEqual(own.read_bytes(),b'private')

    def test_no_space_and_immutable_manifest(self):
        with patch.object(store.shutil,'disk_usage',return_value=SimpleNamespace(free=17)):
            with self.assertRaisesRegex(ValueError,'공간'):self.act('install')
        self.doc['revision']='new'
        with self.assertRaisesRegex(ValueError,'명세 변경'):self.act('install')
        self.assertFalse(self.calls)

    def test_truncation_corruption_and_cancel(self):
        with self.assertRaises(EOFError):
            self.act('install',request=lambda i,n:('build1',0,5,[b'al']))
        self.assertEqual(self.act('status')['status'],'paused')
        self.assertEqual(self.act('cancel')['done'],0)
        with self.assertRaisesRegex(ValueError,'SHA-256'):
            self.act('install',request=lambda i,n:('build1',0,5,[b'wrong']))
        self.assertFalse(self.act('status')['active'])
        self.assertTrue(self.act('retry')['active'])

    def test_recheck_and_links(self):
        def tamper(n,total):
            if n==total:(self.folder/'1'/('high-'+self.doc['files'][0]['sha256'])).write_bytes(b'xxxxx')
        with self.assertRaisesRegex(ValueError,'재검증'):self.act('install',progress=tamper)
        self.assertFalse((self.folder.parent/'active').exists())
        (self.folder.parent/'active').symlink_to(self.base/'external')
        with self.assertRaises(ValueError):self.act('remove')
