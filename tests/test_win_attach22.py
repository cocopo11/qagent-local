"""Offline Windows attach checks. No process, socket or device is opened."""
import json
import os
import socket
import struct
import unittest
from unittest.mock import Mock,patch
from agent import win_attach as a
from agent.execution import ExecutionDisabled

ALIAS='sample-local'
KEY='mock.'+'A'*26
MESSAGES=[{'role':'system','content':'example'},{'role':'user','content':'synthetic'}]
MODEL=(200,{'data':[{'id':ALIAS}]})
PROPS=(200,{'model_path':'sample.gguf','model_alias':ALIAS})
ANSWER=(200,{'model':ALIAS,'choices':[{'message':{'content':'{}'},'finish_reason':'stop'}]})


def table4(ip='127.0.0.1',port=8080,pid=77,state=2):
    return struct.pack('<7I',1,state,int.from_bytes(socket.inet_aton(ip),'little'),socket.htons(port),0,0,pid)


def table6(port):
    return struct.pack('<I16sII16sIIII',1,b'',0,socket.htons(port),b'',0,0,2,99)


class ExistingLocal(unittest.TestCase):
    def setUp(self):
        self.peer=Mock(port=8080,pid=77)
        self.lease=Mock()
        self.client=a.Client(self.peer,self.lease,ALIAS,KEY)
        no_spawn=patch('subprocess.Popen',side_effect=AssertionError('subprocess'))
        no_io=patch('socket.create_connection',side_effect=AssertionError('network'))
        for block in (no_spawn,no_io):
            block.start()
            self.addCleanup(block.stop)

    def test_disabled(self):
        with patch.dict(os.environ,QAGENT_CPU_ONLY='1'),patch.object(a,'owner') as read:
            for fn in (a.main,a.ClientLease().acquire,self.client.connect,lambda:a.inspect(None,{})):
                with self.assertRaises(ExecutionDisabled):fn()
            read.assert_not_called()
        with patch.object(a,'require_execution'),patch.object(a.sys,'platform','win32'),\
                patch.dict(os.environ,QAGENT_ATTACH_ONLY='1',QAGENT_GPU_DIAGNOSTIC='0',
                           QAGENT_ALLOW_GPU='1',CUDA_VISIBLE_DEVICES='0',NVIDIA_VISIBLE_DEVICES='0'):
            with self.assertRaises(a.Denied):a.permission()

    def test_no_urls_and_no_implicit_settings(self):
        good=dict(folder='folder',exe='binary',port=8080,alias=ALIAS)
        a.validate(good)
        for changes in [dict(host='remote'),dict(url='http://127.0.0.1'),dict(key=KEY),
                        *[dict(port=v) for v in (True,-1,0,1023,65536,1.2,'8080','127.0.0.1:8080')],
                        *[dict(alias=v) for v in ('','./id','bad\nid','key:bad','a'*129)]]:
            with self.assertRaises(a.Denied):a.validate({**good,**changes})

    def test_key_binding(self):
        for change in [dict(attach='old'),dict(extra='a'),
                       *[dict(key=v) for v in ('',None,'short',KEY+'\r\n',KEY+',',KEY+' ',KEY*10)]]:
            with self.assertRaises(a.Denied):a.consume_approval({**dict(attach='pin',key=KEY),**change},'pin')
        value=dict(attach='pin',key=KEY)
        self.assertEqual(a.consume_approval(value,'pin'),KEY)
        self.assertNotIn('key',value)

    def test_only_loopback_listener(self):
        with patch.object(a,'tcp_table',side_effect=[table4(),table6(8081)]):
            self.assertEqual(a.owner(8080),77)
        for table in [table4(ip='0.0.0.0'),table4(ip='127.0.0.2'),table4(port=8999),
                      table4(state=5),table4(pid=0),table4()[:-1]]:
            with patch.object(a,'tcp_table',return_value=table),self.assertRaises(a.Denied):
                a.owner(8080)
        with patch.object(a,'tcp_table',side_effect=[table4(),table6(8080)]),self.assertRaises(a.Denied):
            a.owner(8080)

    def test_pid_reuse_or_changed_listener(self):
        p=a.Peer.__new__(a.Peer)
        p.pid=77
        p.port=8080
        p.kernel=Mock()
        p.handle=object()
        for pid,wait in ((78,258),(77,0),(77,0xffffffff)):
            p.kernel.WaitForSingleObject.return_value=wait
            with patch.object(a,'owner',return_value=pid),self.assertRaises(a.Denied):
                p.check()

    def test_reject_before_key(self):
        with patch.object(self.client,'exchange',return_value=MODEL) as request:
            with self.assertRaises(a.Denied):self.client.connect()
            request.assert_called_once_with('/v1/models',auth=False)
        for failure in ((301,None),(500,None),(200,{})):
            with patch.object(self.client,'exchange',return_value=failure) as request:
                with self.assertRaises(a.Denied):self.client.connect()
                self.assertEqual(request.call_count,1)

    def test_model_validation(self):
        for wrong in ((401,None),(200,{'data':[]}),(200,{'data':[{'id':'other'}]}),
                      (200,{'data':[{'id':ALIAS}]*2})):
            with patch.object(self.client,'exchange',side_effect=[(401,None),wrong]),self.assertRaises(a.Denied):
                self.client.connect()
        for changes in [dict(model_path='no'),dict(model_alias='wrong'),dict(is_sleeping=True)]:
            with patch.object(self.client,'exchange',side_effect=[(401,None),MODEL,(200,{**PROPS[1],**changes})]),\
                    self.assertRaises(a.Denied):
                self.client.connect()

    def test_model_drift_no_post(self):
        with patch.object(self.client,'exchange',side_effect=[(401,None),MODEL,PROPS,MODEL,
                (200,dict(PROPS[1],model_path='changed.gguf'))]) as request:
            self.client.connect()
            with self.assertRaises(a.Denied):self.client.ask(MESSAGES)
            self.assertFalse(any('/chat/' in row.args[0] for row in request.call_args_list))

    def test_fixed_chat_and_no_tools(self):
        with patch.object(a,'permission'),patch.object(self.client,'exchange',
                side_effect=[(401,None),MODEL,PROPS,MODEL,PROPS,ANSWER]) as request:
            self.assertEqual(self.client.connect()['endpoint'],'127.0.0.1:8080')
            self.assertEqual(self.client.ask(MESSAGES),{'answer':'{}'})
            self.assertEqual(request.call_args.args,('/v1/chat/completions',a.completion(MESSAGES,ALIAS)))
            self.assertNotIn(KEY,str(request.call_args_list))
        with patch.object(self.client,'exchange') as request:
            with self.assertRaises(ValueError):self.client.ask(MESSAGES+[{'role':'tool','content':'private'}])
            request.assert_not_called()

    def test_stop_on_lost_lock_and_wrong_peer(self):
        with patch.object(a,'permission'),patch.object(a.http.client,'HTTPConnection') as conn:
            self.lease.check.side_effect=a.GuardError('lost')
            with self.assertRaises(a.GuardError):self.client.connect()
            conn.assert_not_called()
            self.lease.check.side_effect=None
            with patch.object(a,'check_peer',side_effect=ValueError('wrong')):
                with self.assertRaises(ValueError):self.client.exchange('/v1/models')
            conn.return_value.request.assert_not_called()
            conn.return_value.close.assert_called_once()

    def test_bad_response_never_relayed(self):
        with patch.object(a,'permission'),patch.object(a,'check_peer'),patch.object(a.http.client,'HTTPConnection') as conn:
            resp=conn.return_value.getresponse.return_value
            resp.status=200
            for b in (b'X'*1048577,json.dumps({'internal':KEY}).encode()):
                resp.read.return_value=b
                with self.assertRaises(a.Denied) as e:self.client.exchange('/v1/models')
                self.assertNotIn(KEY,str(e.exception))
            self.assertFalse(conn.return_value.auto_open)
