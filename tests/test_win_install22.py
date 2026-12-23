"""Offline store tests with synthetic bytes. No executables or weights are launched."""
from contextlib import ExitStack, nullcontext
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from agent import win_catalog as catalog, win_install as store, win_model
from agent.execution import ExecutionDisabled


def fingerprint(data):
    return sha256(data).hexdigest()


def archive(files):
    out = BytesIO()
    with ZipFile(out, 'w') as z:
        for name, content in files.items():
            z.writestr(name, content)
    return out.getvalue()


class Installation(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name).resolve()
        self.home = self.base/'QAgentLocal'/store.STORE
        self.shards = {k:b'GGUF'+bytes([i+1])*25 for i,k in enumerate(catalog.PARTS)}
        self.binaries = {k:('test-only-'+k).encode() for k in catalog.BINS}
        self.downloads, self.requests, self.events = [], [], []
        self.keys = list(self.shards)
        self.packs = {}
        bounds = {}
        for key in ('cpu','cuda','cudart'):
            group = catalog.packages('cpu' if key=='cpu' else 'cuda')[key]
            b = archive({k:self.binaries[k] for k in sorted(group)})
            self.packs[key] = b
            bounds[key] = (key+'.zip',len(b)+512,fingerprint(b))
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.dict(store.ARCHIVES, bounds))
        stack.enter_context(patch.dict(catalog.BINS,{n:fingerprint(b) for n,b in self.binaries.items()}))
        stack.enter_context(patch.dict(store.PARTS,{k:dict(name=k,size=len(b),sha256=fingerprint(b))
                                                  for k,b in self.shards.items()}))

    def fetch(self, key):
        self.requests.append(key)
        data = self.packs[key]
        yield len(data), data[:6]
        yield len(data), data[6:]

    def download(self, item, offset):
        key = item['name']
        self.downloads.append((key,offset))
        b = self.shards[key]
        return store.hub.REV, offset, len(b), [b[offset:]]

    def action(self, operation='status', profile='cpu', stamp=None, download=None, fetch=None):
        if stamp is None:
            stamp = self.action('status',profile)['stamp'] if operation!='status' else ''
        return store.manage(self.base, profile, operation, stamp, lambda *row:self.events.append(row),
                            download=download or self.download, fetch=fetch or self.fetch)

    def test_offline_entry_points(self):
        with patch.dict(os.environ,{'QAGENT_CPU_ONLY':'1'}), patch.object(store.http.client,'HTTPSConnection') as net:
            for operation in (store.main,lambda:next(store.transport('cpu')),
                              lambda:store.hub.download(store.hub.FILES[0],0)):
                with self.assertRaises(ExecutionDisabled):
                    operation()
            net.assert_not_called()
        self.assertFalse(self.home.exists())

    def test_shared_model_and_scoped_deletes(self):
        self.assertFalse(self.action()['ready'])
        self.assertFalse(self.home.exists())
        self.assertTrue(self.action('install')['ready'])
        self.assertTrue(self.action('verify')['ready'])
        self.assertTrue(self.action('install','cuda')['ready'])
        self.assertEqual(self.downloads, [(name,0) for name in self.keys])
        self.assertEqual(self.requests,['cpu','cuda','cudart'])
        self.assertTrue(self.events)
        self.assertTrue(self.action('removeRuntime')['modelReady'])
        self.assertTrue(self.action('verify','cuda')['ready'])
        self.assertFalse(self.action('removeModel')['hasModel'])
        self.assertTrue(self.action('status','cuda')['runtimeReady'])
        self.assertFalse(self.action('status','cuda')['ready'])

    def test_resume_after_interrupted_transfer(self):
        first, second = self.keys
        def interrupted(item, offset):
            if item['name'] == first:
                return self.download(item,offset)
            def blocks():
                yield self.shards[second][:8]
                raise InterruptedError()
            return store.hub.REV, offset, item['size'], blocks()
        with self.assertRaises(InterruptedError):
            self.action('install',download=interrupted)
        status = self.action()
        self.assertEqual(status['partBytes'],8)
        self.assertEqual(status['transfer'],len(self.shards[second])-8)
        self.assertFalse(status['ready'])
        self.assertTrue(self.action('install')['ready'])
        self.assertEqual(self.downloads,[(first,0),(second,8)])
        self.assertEqual(self.requests,['cpu'])

    def test_corrupt_partial_and_reset_preserve_complete_file(self):
        first, second = self.keys
        def wrong(item,offset):
            if item['name'] == first:
                return self.download(item,offset)
            return store.hub.REV, offset, item['size'], [b'x'*item['size']]
        with self.assertRaisesRegex(ValueError,'SHA-256'):
            self.action('install',download=wrong)
        self.assertTrue(self.action()['hasPartial'])
        self.assertFalse(self.action('reset')['hasPartial'])
        self.assertEqual((self.home/'model'/first).read_bytes(),self.shards[first])
        self.assertTrue(self.action('install')['ready'])
        self.assertEqual(self.downloads,[(first,0),(second,0)])

    def test_bad_resume_metadata_or_length_does_not_activate(self):
        for bad in ('revision','start','size','overflow','short'):
            with self.subTest(bad=bad):
                def wrong(item,offset):
                    length = item['size']
                    return ('other' if bad=='revision' else store.hub.REV, int(bad=='start'),
                            length+int(bad=='size'), [b'x'*(length+1 if bad=='overflow' else 4)])
                with self.assertRaises(ValueError):
                    self.action('install',download=wrong)
                self.assertFalse(self.action()['ready'])
                self.action('reset')

    def test_archive_and_payload_pins_before_any_model_transfer(self):
        original = self.packs['cpu']
        self.packs['cpu'] = original+b'x'
        with self.assertRaisesRegex(ValueError,'SHA-256'):
            self.action('install')
        self.assertFalse(self.action()['hasRuntime'])
        self.packs['cpu'] = original
        with patch.dict(catalog.BINS,{catalog.SERVER:'0'*64}):
            with self.assertRaisesRegex(ValueError,'SHA-256'):
                self.action('install')
        self.assertFalse((self.home/'cpu'/catalog.SERVER).exists())
        self.assertFalse(self.downloads)
        self.action('reset')
        self.assertTrue(self.action('install')['ready'])

    def test_archive_traversal_alias_and_incomplete_list(self):
        for bad in ['../skip.dll','C:skip','sub\\skip','SKIP.dll','no-server.txt']:
            data = archive({'skip.dll':b'a',bad:b'b'})
            with self.assertRaises(ValueError):
                store.unpack(BytesIO(data),self.base,{'skip.dll',catalog.SERVER},{},set(),None)
        self.assertFalse(list(self.base.iterdir()))

    def test_space_and_stale_approval_fail_before_fetch(self):
        prior = self.action()
        with patch.object(store.shutil,'disk_usage',return_value=Mock(free=1)):
            with self.assertRaisesRegex(ValueError,'공간'):
                self.action('install')
        self.assertFalse(self.requests)
        self.assertFalse(self.downloads)
        self.action('install')
        with self.assertRaisesRegex(ValueError,'상태'):
            self.action('removeModel',stamp=prior['stamp'])
        self.assertTrue(self.action('verify')['ready'])

    def test_busy_unknown_files_and_hard_links(self):
        self.action('install')
        with store.locked(self.base,'cpu'):
            with self.assertRaises((ValueError,OSError)):
                self.action('removeModel', stamp='ignored')
        foreign = self.home/'cpu'/'foreign.dll'
        foreign.write_bytes(b'keep')
        with self.assertRaisesRegex(ValueError,'알 수 없는'):
            self.action('removeRuntime')
        self.assertEqual(foreign.read_bytes(),b'keep')
        foreign.unlink()
        external = self.base/'manual.gguf'
        external.write_bytes(b'manual')
        alias = self.home/'model'/(self.keys[0]+'.part')
        os.link(external,alias)
        with self.assertRaises(ValueError):
            self.action('removeModel')
        self.assertEqual(external.read_bytes(),b'manual')
        self.assertTrue(alias.exists())

    def test_managed_session_hashes_each_dll_and_shard_under_lock(self):
        self.action('install')
        (self.base/'workspace').mkdir()
        native = os.name == 'nt'
        with patch.dict(os.environ, {'LOCALAPPDATA':str(self.base)}), \
             (nullcontext() if native else patch.object(store,'local_root',return_value=self.base)), \
             patch.object(win_model,'require_execution'), \
             (nullcontext() if native else patch.object(win_model,'secure_file')):
            def inspect():
                with ExitStack() as stack:
                    return win_model.inspect_files(stack,dict(managed=True, profile='cpu',
                        folder=str(self.base/'workspace'),stamp=self.action()['stamp']))
            self.assertEqual(inspect()['parts'],2)
            self.assertEqual(inspect()['libraries'],len(catalog.expected('cpu'))-1)
            for p in (self.home/'cpu'/'ggml.dll', self.home/'model'/self.keys[1]):
                original = p.read_bytes()
                p.write_bytes(original[:-1]+b'x')
                with self.assertRaisesRegex(ValueError,'SHA-256'):
                    inspect()
                with self.assertRaisesRegex(ValueError,'SHA-256'):
                    self.action('verify')
                p.write_bytes(original)

    def test_no_custom_paths_and_no_project_overlap(self):
        for workspace in (self.base,self.base/'QAgentLocal',self.home/'cpu'):
            with self.assertRaises(ValueError):
                store.check_location(self.base,workspace)
        with self.assertRaises(ValueError):
            self.action(profile='../../custom')
        with self.assertRaises(ValueError):
            self.action('custom')
        with self.assertRaises(ValueError):
            store.session_files(None,dict(folder='f',managed=True,profile='cpu',stamp='',exe='x'),'cpu')

    def test_unowned_folder_and_wrong_marker_are_never_adopted(self):
        self.home.mkdir(parents=True)
        saved = self.home/'existing.txt'
        saved.write_bytes(b'keep')
        with self.assertRaisesRegex(ValueError,'관리 폴더'):
            self.action()
        with self.assertRaisesRegex(ValueError,'관리 폴더'):
            self.action('install',stamp='ignored')
        (self.home/'.lock').write_bytes(b'other')
        with self.assertRaisesRegex(ValueError,'소유'):
            self.action('removeModel',stamp='ignored')
        self.assertEqual(saved.read_bytes(),b'keep')
        self.assertEqual({x.name for x in self.home.iterdir()},{'.lock','existing.txt'})

    def test_github_rejects_foreign_redirect_and_oversize(self):
        with patch.object(store,'require_execution'), patch.object(store.http.client,'HTTPSConnection') as https:
            response = https.return_value.getresponse.return_value
            response.status = 302
            response.getheader.return_value = 'https://github.com.other.invalid/asset'
            with self.assertRaises(ValueError):
                list(store.transport('cpu'))
            self.assertEqual(https.call_count,1)
            response.status = 200
            response.getheader.return_value = '9999999999'
            with self.assertRaises(ValueError):
                list(store.transport('cpu'))
            response.read.assert_not_called()
            response.getheader.side_effect = lambda n,d:'4' if n=='Content-Length' else d
            response.read.side_effect = [b'data',b'']
            self.assertEqual(list(store.transport('cpu')),[(4,b'data')])
