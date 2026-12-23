"""JSON Lines. 일반 요청과 별도 상속한 호스트 전용 승인 채널을 분리한다."""
import argparse
import hashlib
import json
from agent.edit_contract import parse as strict_json
import os
import queue
import re
import secrets
import socket
import sys
import threading
import time

from agent.local import server
from agent.apply.controller import describe
from .service import Service

TOKEN=re.compile('[a-f0-9]{32}')
MAX=128*1024


class Task:
    def __init__(self, ids, emit, approval=False):
        self.ids=ids
        self.emit=emit
        self.approval=approval
        self.cancel=threading.Event()
        self.decision=threading.Event()
        self.guard=threading.Lock()
        self.locked=False
        self.buffer=False
        self.expected=None
        self.model_id=None
        self.transfer_id=None
        self.credential=None

    def send(self,event,**payload):
        self.emit(dict(self.ids,event=event,**payload))

    def progress(self,text):
        self.check()
        self.send('phase',text=text)

    def tool(self,text):
        self.check()
        self.send('tool',text=text)

    def stop_model(self):
        rid=self.model_id
        if rid:
            try:
                server.control('cancel',id=rid)
            except (OSError,RuntimeError):
                pass

    def stop(self):
        with self.guard:
            if self.locked and not self.buffer:
                self.send('phase',text='승인된 파일 작업을 안전하게 마치는 중')
                return
            self.cancel.set()
            self.decision.set()
        self.stop_model()

    def check(self):
        if self.cancel.is_set():
            raise InterruptedError

    def approve(self,job,diff,say):
        if not self.approval:
            raise ValueError('전용 호스트 승인 채널이 없습니다. CLI는 대화형 터미널을 사용하세요.')
        binding=dict(operation=job['id'],kind=job['kind'],proposal=job['proposal'],fingerprint=job['fingerprint'],
                     displayHash=hashlib.sha256(diff.encode()).hexdigest(),nonce=secrets.token_hex(32),
                     files=[dict(path=f['path'],before=f['before']['hash'],after=f['after']['hash']) for f in job['files']])
        self.buffer=job['kind']=='buffer'
        if self.buffer:
            binding['document']=job['document']
            summary=f"버퍼에만 반영 · 저장과 Undo는 VS Code에서 직접 수행\n{job['fingerprint']}"
        else:
            summary=describe(job)
        with self.guard:
            self.check()
            self.expected=dict(self.ids,**binding)
            self.expires=time.monotonic()+120
        self.send('approval',binding=binding,diff=diff,summary=summary)
        self.decision.wait(120)
        with self.guard:
            self.expected=None
            if not self.locked or self.cancel.is_set():
                raise InterruptedError
        return True

    def confirm_local(self,op,params):
        if not self.approval:
            raise ValueError('로컬 실행은 전용 호스트 승인이 필요합니다.')
        preview=json.dumps(params,ensure_ascii=False,separators=(',',':'))
        binding=dict(self.ids,nonce=secrets.token_hex(24),op=op,digest=hashlib.sha256(preview.encode()).hexdigest())
        with self.guard:
            self.check()
            self.transfer_id=binding
            self.expires=time.monotonic()+120
            self.decision.clear()
        self.send('localApproval',binding=binding,preview=preview)
        self.decision.wait(120)
        with self.guard:
            self.transfer_id=None
            accepted=self.credential=='approved'
            self.credential=None
            self.decision.clear()
        self.check()
        if not accepted:
            raise InterruptedError

    def transfer(self,profile,body,simulated):
        if not self.approval:
            raise ValueError('별도 전송 동의 필요')
        self.check()
        ident=dict(**self.ids,nonce=secrets.token_hex(24),target=profile.endpoint,model=profile.model,
                   digest=hashlib.sha256(body).hexdigest(),simulated=simulated)
        with self.guard:
            self.check()
            self.transfer_id=ident
            self.expires=time.monotonic()+120
            self.decision.clear()
        self.send('transfer',binding=ident,preview=body.decode(),budget=getattr(self,'preview_budget',None))
        self.decision.wait(120)
        with self.guard:
            self.transfer_id=None
            key=self.credential
            self.credential=None
            self.decision.clear()
        self.check()
        if key is None:
            raise InterruptedError
        return key

    def grant(self,data):
        with self.guard:
            if self.transfer_id:
                entry=dict(data)
                key=entry.pop('credential',None)
                if (entry==self.transfer_id and time.monotonic()<self.expires and isinstance(key,str)
                    and not self.cancel.is_set()):
                    self.transfer_id=None
                    self.credential=key
                    self.decision.set()
                return
            if (self.expected and data==self.expected and time.monotonic()<self.expires
                    and not self.cancel.is_set() and not self.locked):
                self.locked=True
                self.expected=None
                self.decision.set()


class Protocol:
    def __init__(self,service,session,emit,approval):
        self.service=service
        self.session=session
        self.emit=emit
        self.approval=approval
        self.work=queue.Queue(8)
        self.tasks={}
        self.seen=set()
        self.done=threading.Event()

    def input(self,obj):
        if (type(obj)!=dict or obj.get('project')!=self.service.project or obj.get('session')!=self.session
            or not isinstance(obj.get('request'),str) or not TOKEN.fullmatch(obj['request'])):
            return
        rid=obj['request']
        if rid in self.seen:
            return
        self.seen.add(rid)
        task=Task({k:obj[k] for k in ('request','project','session')},self.emit,self.approval)
        op,p=obj.get('op'),obj.get('params',{})
        if not isinstance(op,str) or type(p)!=dict:
            return task.send('error',text='요청 형식 오류')
        if op=='cancel':
            task.send('start',op=op)
            target=p.get('target')
            other=self.tasks.get(target) if type(target)==str else None
            if other:
                other.stop()
            return task.send('done',result=dict(found=bool(other)))
        if op=='close':
            task.send('start',op=op)
            self.shutdown()
            task.send('done',result={})
            return
        self.tasks[rid]=task
        try:
            self.work.put_nowait((task,op,p))
        except queue.Full:
            self.tasks.pop(rid,None)
            task.send('error',text='요청 대기 한도 초과')

    def grant(self,obj):
        if isinstance(obj,dict) and isinstance(obj.get('request'),str):
            task=self.tasks.get(obj['request'])
            if task:
                task.grant(obj)

    def shutdown(self):
        self.done.set()
        for task in list(self.tasks.values()):
            task.stop()

    def run(self):
        while not self.done.is_set():
            try:
                task,op,p=self.work.get(timeout=.1)
            except queue.Empty:
                continue
            began=time.monotonic()
            try:
                task.send('start',op=op)
                data=self.service.handle(op,p,task)
                task.check()
                task.send('done',result=data,seconds=round(time.monotonic()-began,4))
            except (InterruptedError,KeyboardInterrupt):
                task.send('cancelled',text='사용자 취소 또는 승인 만료')
            except Exception as exc:
                if task.cancel.is_set():
                    task.send('cancelled',text='사용자 취소')
                else:
                    reason=str(exc)[:460] if isinstance(exc,(ValueError,RuntimeError,TimeoutError)) else ''
                    task.send('error',code=type(exc).__name__,text=reason or '작업 실패 · 경로, 권한 및 연결 상태 확인')
            finally:
                self.tasks.pop(task.ids['request'],None)
        self.service.close()


def read(stream,callback,disconnect):
    try:
        while line:=stream.readline(MAX+1):
            if len(line)>MAX or not line.endswith(b'\n'):
                break
            try:
                callback(strict_json(line))
            except (ValueError,RecursionError,TypeError):
                continue
    finally:
        disconnect()


def main(argv):
    parser=argparse.ArgumentParser()
    parser.add_argument('--project',required=True)
    parser.add_argument('--session',required=True)
    parser.add_argument('--host',action='store_true')
    args=parser.parse_args(argv)
    if not TOKEN.fullmatch(args.session):
        return 2
    host=None
    if args.host:
        host=socket.socket(fileno=3)
        if host.family!=socket.AF_UNIX:
            return 2
    lock=threading.Lock()
    def emit(data):
        with lock:
            sys.stdout.buffer.write(json.dumps(data,ensure_ascii=True,allow_nan=False).encode()+b'\n')
            sys.stdout.buffer.flush()
    from agent.execution import fixture
    service=Service(args.project)
    from agent.providers import Provider
    service.models=Provider(service.root,{'name':'fixture' if fixture() else 'offline'})
    proto=Protocol(service,args.session,emit,host is not None)
    def listen(fd,fn):
        stream=os.fdopen(os.dup(fd),'rb')
        threading.Thread(target=read,args=(stream,fn,proto.shutdown),daemon=True).start()
    listen(0,proto.input)
    if host:
        listen(3,proto.grant)
    proto.run()
    return 0
