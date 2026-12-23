"""Portable regression cases for the Windows snapshot protocol. No Windows host claim."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import unittest
from agent.windows import Request, relative, SAMPLES
from tools.platform22 import metadata, WIN_FILES

ROOT=Path(__file__).resolve().parents[1]


class StaticHost(unittest.TestCase):
    def setUp(self):
        self.base=Path(self.enterContext(TemporaryDirectory()))
        self.path=self.base/'프로젝트 A'
        self.path.mkdir()
        self.files={n:(ROOT/'examples/portfolio'/n).read_text(encoding='utf-8') for n in SAMPLES}
        for n,b in self.files.items():
            (self.path/n).write_bytes(b.encode())

    def ask(self,op,**params):
        return Request().run(dict(op=op,folder=str(self.path),**params))

    def test_explanations(self):
        for values,expected in [('2,-1,3',5),('-2',0),('10,7',17)]:
            r=self.ask('why',path='Balance.PY',cursor=1,text='sumpos(['+values+'])의 계산 과정')
            self.assertEqual(r['calculated'],expected)
            self.assertNotIn('오프라인 한계',str(r))
        self.assertIn('오프라인 한계',str(self.ask('why',path='balance.py',cursor=1,text='날씨는?')))

    def test_graph_changes(self):
        for modified,expected in [(False,2),(True,3)]:
            if modified:self.files['ledger.py']=self.files['ledger.py'].replace('return False','return True')
            r=self.ask('sample',bodies=self.files,path='batch.py',cursor=3,text='count(["a", None, "a", "b"])')
            self.assertEqual(r['calculated'],expected)
            self.assertTrue({'접수.py','ledger.py','batch.py'}<={x['path'] for x in r['links']})
        r=self.ask('impact',path='ledger.py',cursor=1)
        self.assertTrue({'접수.py','batch.py'}<={x['path'] for x in r['links']})

    def test_ignored_and_sensitive(self):
        for name,data in [('token.py','x=1'),('profile.py','password = "hidden"'),
                          ('ignored.py','x=2'),('private.py','x=3'),
                          ('.qagentignore','IGNORED.py'),('.gitignore','private.py')]:
            (self.path/name).write_bytes(data.encode())
        self.assertEqual(self.ask('index')['files'],len(SAMPLES))
        with self.assertRaises(ValueError):self.ask('search',text='password = "hidden"')

    def test_external_and_stale(self):
        old=self.ask('index')
        for name in ['../outside.py','D:\\a.py','a.py:extra','CON.py','a./x.py','//server/file.py','..','nul']:
            with self.assertRaises(ValueError):relative(name)
        outer=self.base/'outside.py'
        outer.write_bytes(b'print(0)')
        os.link(outer,self.path/'hard.py')
        self.assertEqual(old['files'],self.ask('index')['files'])
        (self.path/'balance.py').write_bytes(b'def foo(): pass')
        with self.assertRaisesRegex(ValueError,'변경'):self.ask('locate',path='ledger.py',stamp=old['stamp'])

    def test_symlink(self):
        outer=self.base/'external'
        outer.mkdir()
        (outer/'file.py').write_bytes(b'x=1')
        try:
            (self.path/'outside').symlink_to(outer,target_is_directory=True)
            (self.path/'outside.py').symlink_to(outer/'file.py')
        except OSError:
            self.skipTest('OS does not permit symlink creation')
        self.assertEqual(self.ask('index')['files'],len(SAMPLES))

    def test_bom_readonly_and_no_execution(self):
        f=self.path/'원본 파일.py'
        b=b'\xef\xbb\xbfraise RuntimeError("must not import")\r\ndef abc(x):\r\n    return x\r\n'
        f.write_bytes(b)
        f.chmod(0o444)
        self.addCleanup(f.chmod,0o600)
        r=self.ask('search',text='ABC')
        self.assertEqual(r['links'][0]['line'],2)
        self.assertEqual(self.ask('locate',path=f.name,stamp=r['stamp'])['body'],b.decode('utf-8-sig'))
        self.assertEqual(f.read_bytes(),b)

    def test_readonly(self):
        for op in ('apply','model','execute','run','test','generate','undo','upload','provider','server'):
            with self.assertRaisesRegex(ValueError,'읽기 전용'):self.ask(op)
        win=metadata(json.loads((ROOT/'vscode/package.json').read_bytes()))
        self.assertFalse(win['capabilities']['untrustedWorkspaces']['supported'])
        self.assertEqual(win['main'],'./dist/windows.js')
        self.assertNotIn('qagent',WIN_FILES)
        self.assertFalse(any(k.startswith(('agent/apply/','agent/providers')) for k in WIN_FILES))
        self.assertEqual({k for k in WIN_FILES if k.startswith('agent/verification/')},
                         {'agent/verification/'+k+'.py' for k in ('__init__','sandbox','worker')})
        option=win['contributes']['configuration']['properties']['qagentLocal.allowModelExecution']
        self.assertIs(option['default'],False)
        self.assertEqual(option['scope'],'machine')
