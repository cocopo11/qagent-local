"""Public CPU regressions. All values here are synthetic, with no service calls."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import unittest
from unittest.mock import patch,Mock
from agent import runtime_install as rt,managed
from agent.execution import ExecutionDisabled
from agent.ide.fixture import Fixture
from agent.ide.service import Service
from agent.ide.stdio import Task
from agent.proposal.expectations import compare_expectations
from agent.repository.numbering import Book,candidates
from agent.evidence13 import citations
from agent.why_context import length_check
from tools.sample12 import create,SOURCE,TEST


class Product(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ,QAGENT_CPU_ONLY='1',QAGENT_HOME=str(self.home/'cache')))
        self.root=create(self.home)
        self.api=Service(str(self.root),Fixture(self.root))
        self.addCleanup(self.api.close)
        self.task=Task({},lambda _:None)
        self.call('open')

    def call(self,op,**params):
        return self.api.handle(op,params,self.task)

    def test_inc_reject_bug(self):
        bad=TEST.replace('inc(4), 5','inc(0), -1')
        answer=json.dumps(dict(edits=[dict(op='create',old='',new=bad,reason='검사')]))
        with patch.object(self.api.models,'generate',return_value=(answer,{})):
            with self.assertRaisesRegex(ValueError,'기대값 충돌'):
                self.call('propose',text='문서에 맞춰 테스트 작성',files=['service.py'],action='testgen')
        self.assertFalse(self.call('versions')['versions'])

    def test_independent(self):
        code={'service.py':SOURCE.replace('정수에 1을 더한 값을 반환한다.','사용 예시')}
        bad={'tests/test_new.py':TEST.replace('inc(4), 5','inc(4), 3')}
        self.assertIn('0/1',compare_expectations(code,bad,'')[1])
        self.assertTrue(compare_expectations(code,bad,'계약: 정수에 1을 더한 값을 반환한다.')[0])
        self.assertTrue(compare_expectations(dict(code,**{'test_old.py':TEST}),bad,'')[0])
        self.assertFalse(compare_expectations(code,{'test_new.py':TEST.replace('from service','from other')},'')[0])

    def test_unproven_generation(self):
        (self.root/'service.py').write_text('def inc(x):\n    return x + 1\n')
        (self.root/'test_public.py').write_text(TEST.replace('inc(4), 5','inc(1), 2'))
        p=self.call('propose',files=['service.py'],action='testgen',text='테스트 작성')['proposal']
        self.assertIn('0/1',str(p['warnings']))
        r=self.call('test',id=p['id'],version=1)
        self.assertFalse(r['verified'])
        if r['results']['baseline']['status']=='성공':
            self.assertEqual(r['results']['supplement']['status'],'성공')
            self.assertIn('독립 검토',r['reason'])

    def test_previously_green(self):
        (self.root/'test_public.py').write_text(TEST.replace('inc(4), 5','inc(4), 3'))
        p=self.call('propose',files=['service.py'],action='edit',text='증가하도록 수정')['proposal']
        r=self.call('test',id=p['id'],version=1)
        self.assertFalse(r['verified'])
        if r['results']['baseline']['status']=='성공':
            self.assertTrue(r['delta']['regression'])
            self.assertEqual(r['results']['final']['status'],'실패')

    def test_balance(self):
        shutil.copyfile(Path(__file__).resolve().parents[1]/'examples/portfolio/balance.py',self.root/'balance.py')
        for x,value in [('2,-1,3',5),('-1',0),('',0),('unknown',None)]:
            r=self.call('why',path='balance.py',cursor=1,text=f'sumpos([{x}])의 계산 과정을 보여 주세요')
            self.assertEqual(r['calculated'],value)
            self.assertEqual(r['items'][0]['topic'],'계산 한계' if value is None else '입력 추적')
            self.assertNotIn('오프라인 한계',str(r))
        self.assertIn('오프라인 한계',str(self.call('why',path='balance.py',text='오늘 날씨가 어떤가요?')))

    def test_quoted_evidence(self):
        b=Book()
        for p in ['handler.py','store.py']:
            b.include(p,'WORKTREE',(self.root/p).read_text())
        def check(text):
            return citations(b,dict(answer=text,candidates=candidates(b,'호출')),'revision',[])
        links,g=check('순서입니다. [E2|return inc(total(items))] [E1]\n길이입니다. [E3|return len(items)]')
        self.assertEqual([(r['path'],r['line']) for r in links],[('handler.py',5),('store.py',2)])
        self.assertEqual(g['semantic'],'미검증')
        for raw in ('[E2|return x]','[E22|return len(items)]','```[E3]```'):
            self.assertFalse(check(raw)[0])

    def test_length(self):
        self.assertTrue(length_check('두 문장으로 설명','a.py에서 호출합니다. 값은 2.5입니다.')['matched'])
        self.assertFalse(length_check('2문장 이내','첫째. 둘째. 셋째.')['matched'])
        self.assertTrue(length_check('한 줄','한 줄입니다.')['matched'])
        self.assertFalse(length_check('최대 3글자','가나다라')['matched'])
        self.assertIsNone(length_check('설명해줘',''))
        with patch.object(self.api.models,'generate',return_value=('하나. 둘. 셋.',{})):
            r=self.call('why',path='service.py',cursor=1,detail=True,text='두 문장으로 설명해 주세요')
            self.assertIn('설명 길이 불일치',str(r['supplement']['warnings']))

    def test_connection_consent(self):
        self.call('provider',name='compatible',model='example',endpoint='http://127.0.0.1:8080/v1/chat/completions')
        args=dict(action='connectionTest',model='example',endpoint=self.api.models.spec.endpoint)
        with patch('agent.managed.require_execution'),patch('agent.managed.http.client.HTTPConnection') as conn:
            with self.assertRaises(ValueError):self.call('localAction',**args)
            conn.assert_not_called()
            with patch.object(self.task,'confirm_local') as consent:
                r=conn.return_value.getresponse.return_value
                r.status=200
                r.read.return_value=b'{"data":[{"id":"example"}]}'
                self.assertTrue(self.call('localAction',**args)['connected'])
                consent.assert_called_once()
                conn.return_value.request.assert_called_once_with('GET','/v1/models')
                r.read.return_value=b'{"data":[]}'
                with self.assertRaises(ValueError):self.call('localAction',**args)

    def test_runtime_guards(self):
        with self.assertRaises(ExecutionDisabled):next(rt.fetch())
        with self.assertRaises(ExecutionDisabled):self.call('catalogAction',base=str(self.home),action='runtimeInstall')
        with patch('agent.managed.require_execution'),patch('agent.runtime_install.manage') as transfer:
            with self.assertRaisesRegex(ValueError,'승인'):
                self.call('catalogAction',base=str(self.home),action='runtimeInstall')
            transfer.assert_not_called()

    def test_hardware(self):
        info=dict(gpu='RTX 5090',driver='621.47',free=29000,available=14000)
        for f in rt.SYSTEM:(self.home/f).write_bytes(b'synthetic')
        with patch.object(rt,'LIBDIRS',[str(self.home)]),patch.object(rt,'require_execution'), patch.object(
                rt.platform,'freedesktop_os_release',return_value={'ID':'ubuntu','VERSION_ID':'24.04'}):
            def result(**params):
                return rt.environment(self.home,self.root,dict(info,**params),self.task.check)
            self.assertTrue(result()['compatible'])
            self.assertFalse(result(gpu=None)['compatible'])
            self.assertFalse(result(driver='unknown')['compatible'])
            (self.home/rt.SYSTEM[0]).unlink()
            self.assertFalse(result()['compatible'])
            self.assertIn(rt.SYSTEM[0],result()['missing'])

    def test_install(self):
        digest=lambda b:hashlib.sha256(b).hexdigest()
        payload={'llama-server':b'placeholder','library':b'other'}
        stream=io.BytesIO()
        with tarfile.open(fileobj=stream,mode='w:gz') as tar:
            for name,body in payload.items():
                row=tarfile.TarInfo('sample/'+name)
                row.size=len(body)
                tar.addfile(row,io.BytesIO(body))
        data=stream.getvalue()
        blocks=[(len(data),data[:10]),(len(data),data[10:])]
        with patch.object(rt,'PAYLOAD',{n:digest(b) for n,b in payload.items()}),patch.object(rt,'SHA',digest(data)):
            with patch.object(rt.shutil,'disk_usage',return_value=Mock(free=0)):
                with self.assertRaisesRegex(ValueError,'공간'):rt.stage(self.home,blocks,self.task)
            with self.assertRaisesRegex(ValueError,'SHA'):rt.stage(self.home,blocks[:1],self.task)
            folder=self.home/'b13435'
            self.assertFalse(folder.exists())
            rt.stage(self.home,blocks,self.task)
            self.assertTrue(rt.verified(folder,self.task.check))
            (folder/'library').write_bytes(b'damaged')
            self.assertFalse(rt.verified(folder,self.task.check))
            rt.stage(self.home,blocks,self.task)
            self.assertTrue(list(self.home.glob('.rejected-*/previous/library')))
            self.assertTrue(rt.verified(folder,self.task.check))
