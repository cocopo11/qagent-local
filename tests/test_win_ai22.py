"""CPU-only tests for Windows prompts, proposal boundaries and offline checks."""
import json
import os
import struct
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent.execution import ExecutionDisabled
from agent.win_examples import compare, cases, validate
from agent.win_model import main, completion, answer, shards, owns_connection
from agent.win_proposal import decode, prompt
from agent.win_model import Session, profile_of, backend_args, validate_backend, offloaded
from agent.win_guard import validate_resources, acquire_linux_lock, Reservation
from unittest.mock import Mock
from agent.windows import Request

BEFORE='def refund(paid, fee):\n    return paid + fee'
AFTER='def refund(paid, fee):\n    return max(0, paid - fee)'
CASES=json.dumps([{'args':[3,5],'expected':0},{'args':[6,2],'expected':4}])


class WindowsAI(unittest.TestCase):
    def setUp(self):
        self.folder=Path(self.enterContext(TemporaryDirectory()))
        self.file=self.folder/'원본.py'
        self.data=('\ufeff# 그대로\n'+BEFORE+'\n\ndef other():\n    return "private example"\n').replace('\n','\r\n').encode()
        self.file.write_bytes(self.data)
        self.msg=dict(folder=str(self.folder),path=self.file.name,cursor=3,mode='fix',text='최소값은 0원')

    def context(self):
        return Request().run(dict(self.msg,op='context'))

    def propose(self,stamp,code=AFTER):
        return Request().run(dict(self.msg,op='proposal',stamp=stamp,
                                  answer=json.dumps(dict(explanation='차액을 계산합니다.',code=code))))

    def test_scope_bom_crlf_and_private_examples(self):
        self.msg.update(cases=CASES,hidden='HIDDEN',expected='ANSWER')
        ctx=self.context()
        data=completion(ctx['messages'],'local')
        for s in ('HIDDEN','ANSWER','private example','원본.py',str(self.folder),'expected'):
            self.assertNotIn(s,json.dumps(data,ensure_ascii=False))
        self.assertIn('refund',str(data))
        proposal=self.propose(ctx['stamp'])
        self.assertEqual(('\ufeff'+proposal['after']).encode(),self.data.replace(
            b'return paid + fee',b'return max(0, paid - fee)'))
        self.assertEqual(self.file.read_bytes(),self.data)

    def test_stale_discard(self):
        old=self.context()['stamp']
        (self.folder/'second.py').write_bytes(b'x = 1\n')
        with self.assertRaisesRegex(ValueError,'변경'):
            self.propose(old)

    def test_reject_extra_top_level_signature_import_or_decorator(self):
        stamp=self.context()['stamp']
        for bad in [AFTER+'\nprint(1)',AFTER.replace('paid,','amount,'),AFTER.replace('refund','other'),
                    '@decorator\n'+AFTER, BEFORE.replace('return','import os\n    return'),
                    AFTER.replace(' - ','\u202e - '),AFTER+'\n# password = "private"']:
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.propose(stamp,bad)

    def test_generation_only_stubs(self):
        self.msg.update(mode='generate')
        with self.assertRaises(ValueError):
            self.context()
        self.file.write_bytes(b'def refund(paid, fee):\n    pass')
        self.msg['cursor']=1
        self.assertEqual(self.propose(self.context()['stamp'])['after'],AFTER)

    def test_review_is_text_only(self):
        self.msg.update(mode='review',text='')
        ctx=self.context()
        row=Request().run(dict(self.msg,op='proposal',stamp=ctx['stamp'],answer='{"explanation":"오류"}'))
        self.assertEqual(row,{'explanation':'오류'})
        for bad in ('{"explanation":"a","explanation":"b"}','{"explanation":"a","code":"x"}','[]'):
            with self.assertRaises(ValueError):
                decode(bad,'review')

    def test_ignored_and_sensitive(self):
        for name in ('test_refund.py','tests/other.py','answers/a.py','foo_test.py','conftest.py','solution.py'):
            p=self.folder/name
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(self.data)
            self.msg['path']=name
            with self.assertRaises(ValueError):
                self.context()
        for text in ('password = "hidden"', 'x\u202ey', ' '):
            with self.assertRaises(ValueError):
                prompt('fix',text,BEFORE)

    def test_bounded_arithmetic_and_loop(self):
        result=compare(BEFORE,AFTER,CASES)
        self.assertTrue(result['passed'])
        self.assertFalse(result['before'][0]['ok'])
        self.assertFalse(compare(AFTER,BEFORE,CASES)['passed'])
        code='def f(xs: list[int]) -> int:\n    t=0\n    for x in xs:\n        if x>0: t+=x\n    return t'
        self.assertTrue(compare(code,code,'[{"args":[[2,-1,3]],"expected":5}]')['passed'])
        self.assertFalse(compare(code,code,'[{"args":[[1]],"expected":true}]')['passed'])

    def test_unsupported_and_limits(self):
        for suffix in ('open("x")','().__class__','eval("2")','x**x','[x for x in y]','__import__("os")'):
            with self.assertRaises(ValueError):
                validate('def f(x): return '+suffix)
        for raw in ('[]','[1]','[{"args":[1],"expected":false,"extra":2}]',
                    '[{"args":[1],"expected":1.2}]','[{"args":[1],"expected":999999999999999999999999}]'):
            with self.assertRaises(ValueError):
                cases(raw)
        for expr in ('paid // 0','fee * 9223372036854775807','unknown','[1] * 1000000000'):
            self.assertFalse(compare(BEFORE,'def refund(paid, fee): return '+expr,CASES)['passed'])

    def test_explicit_gpu_and_denials(self):
        self.assertEqual(profile_of({}),'cpu')
        self.assertEqual(backend_args('cpu'),['--device','none','-ngl','0'])
        self.assertEqual(backend_args('cuda'),['--device','CUDA0','-ngl','24','--fit','off','--log-verbosity','4'])
        with self.assertRaises(ValueError):
            profile_of(dict(profile='automatic'))
        with patch.dict(os.environ,QAGENT_CPU_ONLY='1'), patch('subprocess.Popen') as proc:
            with self.assertRaises(ExecutionDisabled):
                Reservation().start()
            with self.assertRaises(ExecutionDisabled):
                profile_of(dict(profile='cuda'))
            proc.assert_not_called()

    def test_gpu_pins_and_cpu_backend(self):
        from agent.pinned import FILES
        parts=[f['sha256'] for f in FILES]
        libs=[Path('ggml-cuda.dll')]
        validate_backend('cuda',libs,parts)
        validate_backend('cpu',[Path('ggml-cpu.dll')],['other'])
        for p,l,h in [('cuda',[],parts),('cuda',libs,parts[::-1]),('cpu',libs,parts),
                      ('cuda',libs+[Path('ggml-vulkan.dll')],parts)]:
            with self.assertRaises(ValueError):
                validate_backend(p,l,h)

    def test_resource_boundaries_no_hardware(self):
        ok='NVIDIA GeForce RTX 5090,32607,5000,27000,19'
        disk=16*1024**3
        validate_resources(ok,'',11000,disk)
        for values in [(ok,'123',15000,disk),(ok,'',10999,disk),(ok,'',12000,15*1024**3)]:
            with self.assertRaises(ValueError):
                validate_resources(*values)
        for data in ['N/A',ok+'\n'+ok,ok.replace('5090','4090'),ok.replace('5000','5500'),
                     ok.replace('27000','26999'),ok.replace('19','20'),ok.replace('19','N/A')]:
            with self.assertRaises(ValueError):
                validate_resources(data,'',12000,disk)

    def test_device_placement_and_one_token_probe(self):
        self.assertFalse(offloaded(b'offloaded 0/42 layers to GPU'))
        self.assertFalse(offloaded(b'load_tensors: offloading 24 repeating layers to GPU'))
        self.assertFalse(offloaded(b'load_tensors: offloaded 23/42 layers to GPU'))
        self.assertTrue(offloaded(b'0.00.009.124 I load_tensors: offloaded 24/42 layers to GPU\r\n'))
        self.assertTrue(offloaded(b'load_tensors: offloaded 24/42 layers to GPU'))
        s=Session()
        s.guard=Mock()
        s.offload=Mock()
        s.offload.wait.return_value=False
        s.http=Mock()
        with self.assertRaises(ValueError):
            s.smoke()
        s.http.assert_not_called()
        s.offload.wait.return_value=True
        s.http.return_value=(200,dict(usage=dict(completion_tokens=1),choices=[dict(finish_reason='length')]))
        s.smoke()
        self.assertEqual(s.http.call_args.args[1]['max_tokens'],1)
        s.http.return_value=(200,dict(usage=dict(completion_tokens=2),choices=[]))
        with self.assertRaises(ValueError):
            s.smoke()

    def test_lost_guard_aborts_requests(self):
        s=Session()
        s.guard=Mock()
        s.guard.check.side_effect=ValueError('lost')
        with patch('agent.win_model.require_execution'), patch('http.client.HTTPConnection') as conn:
            with self.assertRaisesRegex(ValueError,'lost'):
                s.http('/health')
            conn.assert_not_called()

    @unittest.skipUnless(os.name=='posix','flock needs Linux')
    def test_exclusive_lease_on_temporary_file(self):
        path=self.folder/'test.lock'
        fd=acquire_linux_lock(path)
        try:
            with self.assertRaises(BlockingIOError):
                acquire_linux_lock(path)
        finally:
            os.close(fd)
        os.close(acquire_linux_lock(path))
        link=self.folder/'link'
        try:
            link.symlink_to(path)
        except OSError:
            return
        with self.assertRaises(ValueError):
            acquire_linux_lock(link)

    def test_protocol_and_cpu_lock(self):
        with patch.dict(os.environ,QAGENT_CPU_ONLY='1',QAGENT_ALLOW_MODEL_EXECUTION='1'),self.assertRaises(ExecutionDisabled):
            main()
        reply={'choices':[dict(finish_reason='stop',message=dict(content='ok'))]}
        self.assertEqual(answer(reply),'ok')
        reply['choices'][0]['finish_reason']='length'
        with self.assertRaises(ValueError):
            answer(reply)
        with self.assertRaises(ValueError):
            completion([{'role':'tool','content':'data'}],'x')

    def test_shards_order(self):
        self.assertEqual(shards(Path('x-00001-of-00002.gguf'))[-1].name,'x-00002-of-00002.gguf')
        for s in ('x-00002-of-00002.gguf','x-00001-of-00000.gguf','x-00001-of-99999.gguf','x.txt'):
            with self.assertRaises(ValueError):
                shards(Path(s))

    def test_exact_connection_owner(self):
        row=(5,16777343,1534,16777343,5843,122)
        table=struct.pack('<7I',1,*row)
        self.assertTrue(owns_connection(table,row))
        for i in range(6):
            other=list(row)
            other[i]+=1
            self.assertFalse(owns_connection(table,tuple(other)))
        self.assertFalse(owns_connection(table[:-1],row))

    def test_no_shadowing_or_ambiguous_inputs(self):
        with self.assertRaises(ValueError):
            cases('[{"args":[],"expected":true,"expected":false}]')
        with self.assertRaises(ValueError):
            validate('def f(x):\n    return max(x,0)\n    max=2')
