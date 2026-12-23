"""Windows read-only snapshots, recovery bytes and project sandbox contracts."""
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from agent.windows import Request
from agent.win_project import compare, discover, snapshot

ORIGINAL = 'def refund(paid, fee):\r\n    return paid + fee\r\n'
AFTER = ORIGINAL.replace('paid + fee','max(0, paid - fee)')
TEST = 'import unittest\nfrom ledger import refund\nclass TestLedger(unittest.TestCase):\n    def test_value(self):\n        self.assertEqual(refund(8, 3), 5)\n'


class ProjectTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name).resolve()
        self.raw=b'\xef\xbb\xbf'+ORIGINAL.encode()
        self.path=self.folder/'ledger.py'
        self.path.write_bytes(self.raw)
        (self.folder/'test_ledger.py').write_text(TEST,encoding='utf-8',newline='')
        self.files={'ledger.py':ORIGINAL,'test_ledger.py':TEST}
        self.packet=dict(kind='project',runner='unittest',files=self.files,target='ledger.py',
                         tests=['test_ledger.py'],after=AFTER)

    def ask(self, op, path='ledger.py', **args):
        return Request().run(dict(op=op,path=path,folder=str(self.folder),**args))

    def test_recovery_uses_disk_bytes_and_keeps_bom(self):
        a=self.ask('recovery')
        self.assertEqual(a['body'],ORIGINAL)
        self.assertEqual(a['raw'],sha256(self.raw).hexdigest())
        self.assertTrue(a['bom'])
        self.assertEqual(self.path.read_bytes(),self.raw)
        self.path.write_bytes(ORIGINAL.encode())
        b=self.ask('recovery')
        self.assertFalse(b['bom'])
        self.assertNotEqual(b['raw'],a['raw'])
        self.assertEqual(a['body'],b['body'])

    def test_outside_ignored_and_sensitive_files_never_become_recovery_sources(self):
        (self.folder/'secret.py').write_text('password = '+repr('private' * 4))
        with self.assertRaises(ValueError):self.ask('recovery',path='secret.py')
        (self.folder/'.qagentignore').write_text('ledger.py\n')
        for name in ['ledger.py','../ledger.py','D:/ledger.py']:
            with self.assertRaises(ValueError):self.ask('recovery',path=name)
        self.assertEqual(self.path.read_bytes(),self.raw)

    def test_scope_and_snapshot_are_separate_from_prompt(self):
        ctx=self.ask('context',mode='fix',cursor=1,text='subtract')
        self.assertNotIn('TestLedger',str(ctx))
        snap=self.ask('projectTests',stamp=ctx['stamp'])
        self.assertEqual(snap['files'],self.files)
        self.assertEqual(snap['tests'],['test_ledger.py'])
        self.assertNotIn('folder',snap)
        self.path.write_bytes(AFTER.encode())
        with self.assertRaises(ValueError):self.ask('projectTests',stamp=ctx['stamp'])

    def test_project_and_test_boundaries(self):
        files={k:'def f(x):\n    return x\n' for k in ['test.py','tests.py','tests/helper.py','foo_test.py','test_math.py','__tests__/foo.py','conftest.py']}
        for name,body in files.items():
            p=self.folder/name
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text(body)
            with self.assertRaises(ValueError):self.ask('context',path=name,mode='fix',cursor=1,text='x')
            with self.assertRaises(ValueError):discover({**self.files,**files},name)
        tests=discover({**self.files,**files},'ledger.py')
        self.assertEqual(tests,['foo_test.py','test.py','test_ledger.py','test_math.py','tests.py'])

    def test_incomplete_and_ambiguous_snapshots(self):
        with self.assertRaises(ValueError):snapshot(self.files,'ledger.py','stamp',1)
        for other in ['../leak.py','LEDGER.py','D:/folder.py','a\\b.py','notes.txt']:
            with self.assertRaises(ValueError):
                discover({**self.files,other:'a=0'},'ledger.py')
        with self.assertRaises(ValueError):discover({'ledger.py':ORIGINAL},'ledger.py')
        with self.assertRaises(ValueError):discover({**self.files,'bad.py':'\x00'},'ledger.py')
        with self.assertRaises(ValueError):discover({**self.files,'too.py':'a'*250001},'ledger.py')

    def test_reject_altered_test_list_unknown_keys_and_wrong_target(self):
        for change in [dict(tests=[]),dict(target='test_ledger.py'),dict(runner='cmd'),
                       dict(after=ORIGINAL),dict(command='ignored'),dict(tests=['ledger.py'])]:
            runner=Mock()
            with self.assertRaises(ValueError):compare(dict(self.packet,**change),runner)
            runner.run.assert_not_called()

    def result(self, status, name='test_ledger.TestLedger.test_value'):
        return dict(state='done',total=1,tests=[dict(name=name,status=status)])

    def test_same_tests_run_both_versions(self):
        for kind in ('unittest','pytest'):
            runner=Mock()
            runner.run.side_effect=[{'state':'ready'},self.result('fail'),self.result('pass')]
            answer=compare(dict(self.packet,runner=kind),runner)
            self.assertTrue(answer['passed'])
            self.assertEqual(answer['before']['fail'],1)
            self.assertEqual(answer['after']['pass'],1)
            self.assertEqual(runner.run.call_args_list[1].args,(self.files,['test_ledger.py'],kind))
            self.assertEqual(runner.run.call_args_list[2].args,({**self.files,'ledger.py':AFTER},['test_ledger.py'],kind))
            self.assertEqual(self.files['ledger.py'],ORIGINAL)

    def test_failed_skipped_and_errors_cannot_pass(self):
        for status in ('fail','skip','error'):
            runner=Mock()
            runner.run.side_effect=[{'state':'ready'},self.result('pass'),self.result(status)]
            result=compare(self.packet,runner)
            self.assertFalse(result['passed'])
            self.assertEqual(result['failed'],['test_ledger.TestLedger.test_value'])

    def test_missing_isolation_changed_collection_and_empty_tests(self):
        for final in [dict(state='done',total=0,tests=[]),dict(state='timeout'),self.result('pass','other'),
                      self.result('unknown'),dict(state='dependency')]:
            runner=Mock()
            runner.run.side_effect=[{'state':'ready'},self.result('fail'),final]
            with self.assertRaises(ValueError):compare(self.packet,runner)
        runner=Mock()
        runner.run.return_value={'state':'blocked'}
        with self.assertRaises(ValueError):compare(self.packet,runner)
        self.assertEqual(runner.run.call_count,1)
