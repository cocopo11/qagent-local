"""실제 모델·네트워크 없이 설치 상태와 사용자 파일 보호를 검증한다."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from agent import model_store as manager


class Distribution(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.base=manager.location(self.root)
        self.spec=manager.asset('draft')
        self.dest,self.part,self.meta=manager.paths(self.base,self.spec)

    def action(self,action,key='draft',**kwargs):
        return manager.manage(self.root,key,action,**kwargs)['rows'][int(key=='review')]

    def test_pause_reopen_resume_verify_switch_delete(self):
        log=[]
        with self.assertRaises(InterruptedError):
            self.action('install',control=lambda:'pause' if len(log)==3 else None,emit=log.append)
        self.assertEqual(self.action('status')['done'],3*manager.UNIT)
        self.assertEqual(self.action('resume',emit=log.append)['status'],'installed')
        self.assertEqual([x['done'] for x in log],list(range(manager.UNIT,self.spec.size+1,manager.UNIT)))
        self.assertTrue(all(x['eta']>=0 for x in log))
        self.assertEqual(self.action('verify')['done'],self.spec.size)
        self.assertEqual(self.action('install','review')['status'],'installed')
        other=self.root/'mine.txt'
        other.write_text('mine')
        self.assertEqual(self.action('remove')['status'],'empty')
        self.assertEqual(self.action('verify','review')['status'],'installed')
        self.assertEqual(other.read_text(),'mine')

    def test_cancel(self):
        self.assertEqual(self.action('install',control=lambda:'cancel')['status'],'empty')
        with self.assertRaises(InterruptedError):self.action('install',control=lambda:'pause')
        self.assertEqual(self.action('cancel')['status'],'empty')
        self.assertFalse(self.meta.exists() or self.part.exists())

    def test_disk_and_profiles(self):
        with patch.object(manager.shutil,'disk_usage',return_value=SimpleNamespace(free=self.spec.size-1)):
            with self.assertRaisesRegex(ValueError,'공간'):self.action('install')
        self.assertFalse(self.meta.exists() or self.part.exists())
        for key in ['low','../review','url']:
            with self.assertRaises(ValueError):self.action('install',key)

    def test_fault_and_retry(self):
        with self.assertRaisesRegex(ValueError,'SHA-256'):
            self.action('install',request=lambda off:(self.spec.revision,off,self.spec.size,[b'x'*self.spec.size]))
        self.assertEqual(self.action('retry')['status'],'installed')
        self.dest.write_bytes(b'changed')
        self.assertEqual(self.action('status')['status'],'damaged')
        with self.assertRaisesRegex(ValueError,'격리'):self.action('verify')
        self.assertEqual(self.action('retry')['status'],'installed')
        self.assertEqual(len(list(self.base.glob('.rejected-*'))),2)

    def test_corrupted_record_and_no_clobber(self):
        self.part.write_bytes(b'first')
        self.meta.write_bytes(b'{')
        self.assertEqual(self.action('status')['status'],'damaged')
        with self.assertRaises(ValueError):self.action('resume')
        self.assertEqual(self.action('retry')['status'],'installed')
        archived=next(self.base.glob('.rejected-*'))
        self.assertEqual((archived/self.part.name).read_bytes(),b'first')

    def test_refuse_links(self):
        victim=self.root/'existing'
        victim.write_text('unrelated')
        self.part.symlink_to(victim)
        with self.assertRaises(ValueError):self.action('remove')
        self.assertEqual(victim.read_text(),'unrelated')
