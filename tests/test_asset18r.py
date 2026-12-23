from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from tools.asset18 import Asset, receive


class OfflineTransfer(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.folder = Path(td.name)
        self.spec = Asset('high','sample',6,sha256(b'abcdef').hexdigest())

    def run_parts(self, *blocks, revision='sample', start=None, total=6, progress=lambda *_:None):
        return receive(self.folder,self.spec,lambda n:(revision,n if start is None else start,total,blocks),progress)

    def test_interruption(self):
        observed = []
        def stop(n,total):
            observed.append((n,total))
            raise InterruptedError
        with self.assertRaises(InterruptedError):
            self.run_parts(b'abc',b'def',progress=stop)
        self.assertEqual(observed,[(3,6)])
        with self.assertRaises(ValueError):self.run_parts(b'abcdef',start=0)
        with self.assertRaises(ValueError):self.run_parts(b'def',revision='other')
        with self.assertRaises(ValueError):self.run_parts(b'def',total=7)
        with next(self.folder.glob('*.part')).open('ab') as f:f.write(b'x')
        dest = self.run_parts(b'def',start=3)
        self.assertEqual(dest.read_bytes(),b'abcdef')
        self.assertEqual(receive(self.folder,self.spec,lambda n:self.fail()),dest)
        dest.write_bytes(b'abcdex')
        with self.assertRaises(ValueError):self.run_parts()
        self.assertEqual(dest.read_bytes(),b'abcdex')

    def test_partial_corruption(self):
        with self.assertRaises(EOFError):self.run_parts(b'ab')
        part = next(self.folder.glob('*.part'))
        for value in (b'ax',b'a'):
            part.write_bytes(value)
            with self.assertRaises(ValueError):self.run_parts(b'cdef')

    def test_bad_digest(self):
        with self.assertRaises(ValueError):self.run_parts(b'abcdefg')
        with self.assertRaises(ValueError):self.run_parts(b'abcxef')
        self.assertFalse((self.folder/('high-'+self.spec.digest)).exists())

    def test_deferred_and_invalid(self):
        for profile in ('low','../local','unknown'):
            with self.assertRaises(ValueError):Asset(profile,'sample',6,self.spec.digest)

    def test_after_last_block(self):
        def stop(*_):raise InterruptedError
        with self.assertRaises(InterruptedError):self.run_parts(b'abcdef',progress=stop)
        self.assertEqual(receive(self.folder,self.spec,lambda _:self.fail()).read_bytes(),b'abcdef')

    def test_first_uncommitted_block(self):
        import json
        from unittest.mock import patch
        from tools import asset18
        checkpoint = asset18._checkpoint
        def cut(meta,spec,offset,state):
            if offset > 0:
                raise InterruptedError
            checkpoint(meta,spec,offset,state)
        with patch.object(asset18, '_checkpoint', cut):
            with self.assertRaises(InterruptedError):
                self.run_parts(b'abc',b'def')
        self.assertEqual(next(self.folder.glob('*.part')).read_bytes(),b'abc')
        self.assertEqual(json.loads(next(self.folder.glob('*.json')).read_bytes())['offset'],0)
        self.assertEqual(self.run_parts(b'abcdef',start=0).read_bytes(),b'abcdef')

    def test_zero_checkpoint_failure(self):
        from unittest.mock import patch
        with patch('tools.asset18._checkpoint', side_effect=OSError('full')):
            with self.assertRaises(OSError):
                self.run_parts(b'abcdef')
        self.assertEqual(next(self.folder.glob('*.part')).stat().st_size,0)
        self.assertEqual(self.run_parts(b'abcdef',start=0).read_bytes(),b'abcdef')

    def test_rejected_parts_preserved_on_retry(self):
        import json
        for payload in (b'abcxef',b'abcxeg'):
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                self.run_parts(payload)
        rejected = list(self.folder.glob('.rejected-*'))
        self.assertEqual(len(rejected),2)
        self.assertFalse(list(self.folder.glob('*.part')))
        self.assertFalse(list(self.folder.glob('*.json')))
        self.assertEqual(self.run_parts(b'abcdef',start=0).read_bytes(),b'abcdef')
        self.assertEqual({next(p.glob('*.part')).read_bytes() for p in rejected},{b'abcxef',b'abcxeg'})
        for folder in rejected:
            meta = json.loads(next(folder.glob('*.json')).read_bytes())
            self.assertEqual(meta['offset'],6)
            self.assertEqual(meta['prefix'],sha256(next(folder.glob('*.part')).read_bytes()).hexdigest())

    def test_old_missing_metadata_is_preserved(self):
        part=self.folder/('high-'+self.spec.digest+'.part')
        part.write_bytes(b'unknown')
        with self.assertRaises(ValueError):
            receive(self.folder,self.spec,lambda n:self.fail())
        self.assertEqual(part.read_bytes(),b'unknown')

    def test_bad_partial_record_is_preserved(self):
        with self.assertRaises(EOFError):
            self.run_parts(b'ab')
        meta=next(self.folder.glob('*.json'))
        for body in [b'{}',b'null',b'[]',b'1',b'{']:
            meta.write_bytes(body)
            with self.assertRaises(ValueError):
                receive(self.folder,self.spec,lambda n:self.fail())
            self.assertEqual(meta.read_bytes(),body)
            self.assertEqual(next(self.folder.glob('*.part')).read_bytes(),b'ab')

    def test_failed_quarantine_preserves_metadata(self):
        from unittest.mock import patch
        rename=Path.rename
        def deny_part(path,dest):
            if path.suffix=='.part':
                raise OSError('rename failed')
            return rename(path,dest)
        with patch.object(Path,'rename',deny_part):
            with self.assertRaises(OSError):
                self.run_parts(b'abcxef')
        self.assertEqual(next(self.folder.glob('*.part')).read_bytes(),b'abcxef')
        self.assertTrue(next(self.folder.glob('*.json')).is_file())
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            receive(self.folder,self.spec,lambda n:self.fail())
        self.assertEqual(self.run_parts(b'abcdef',start=0).read_bytes(),b'abcdef')

class OfflineRecovery(unittest.TestCase):
    def test_lost_connection_then_resume(self):
        """Only bytes flushed and recorded before the disconnect are reused."""
        data = b'abcdef'
        spec = Asset('high','sample',len(data),sha256(data).hexdigest())
        def disconnected():
            yield data[:3]
            raise ConnectionResetError('synthetic network loss')
        offsets = []
        def fetch(n):
            offsets.append(n)
            return 'sample',n,len(data),disconnected() if not n else [data[n:]]
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ConnectionResetError):
                receive(Path(tmp),spec,fetch)
            self.assertEqual(receive(Path(tmp),spec,fetch).read_bytes(),data)
            self.assertEqual(offsets,[0,3])
