"""세션별 모델 경계. 일반 요청과 외부 전송 승인을 분리한다."""
from contextvars import ContextVar
from dataclasses import dataclass
from hashlib import sha256
import http.client
import json
import re
import secrets
import time
import threading
import socket
from agent.edit_contract import parse,structured,Invalid
from typing import Protocol
from urllib.parse import urlsplit

from agent.execution import allowed, policy, require_execution
from agent.repository.explorer import SECRET
from agent.local.formats import SCHEMAS,FIELDS,record,choice,TEXT

remaining = ContextVar('request_budget',default=None)
portable = ContextVar('portable_prompt', default=False)
CATALOG = {'offline':0,'mock':32768,'fixture':32768,'llama':16384,'qlora-a':1024,
           'qlora-b':1024,'openai':8192,'compatible':8192,'cpu':8192,'gpu':16384}


class ModelProvider(Protocol):
    def models(self): ...
    def profile(self): ...
    def state(self): ...
    def generate(self,task,instance,prompt,limit,timeout=None,*,output_format=None): ...
    def cancel(self,task): ...


def encode(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(',',':')).encode()


def request_body(model,stream,messages,limit,output_format=None,small=False):
    payload=dict(model=model,messages=messages,stream=stream,max_tokens=limit)
    if output_format:
        schema=SCHEMAS['plan' if output_format=='grammar' else output_format]
        if small and output_format in ('review','edits'):
            width=len(FIELDS) if output_format=='review' else 4
            rows=dict(type='array',maxItems=6 if output_format=='review' else 8,
                      items=dict(type='array',items=TEXT,minItems=width,maxItems=width))
            schema=record(status=choice('clean','issues','unknown'),issues=rows) if output_format=='review' else record(edits=rows)
        payload['response_format']=dict(type='json_schema',json_schema=dict(name='qagent',strict=True,schema=schema))
    return encode(payload)


@dataclass(frozen=True)
class Profile:
    name:str
    model:str=''
    endpoint:str=''
    length:int=0
    stream:bool=False
    schema:bool=False
    device:str='none'
    offload:int=0
    required_mib:int=0
    why_output:int=768
    timeout:int=240
    first_timeout:int=60

    @classmethod
    def parse(cls,data):
        if not isinstance(data,dict) or set(data)-{'name','endpoint','model','length','stream','schema','offload','required_mib','why_output','timeout','first_timeout'}:
            raise ValueError('공급자 설정 필드 오류')
        n=data.get('name')
        if n not in CATALOG:
            raise ValueError('등록되지 않은 공급자')
        remote=n in ('compatible','openai','cpu','gpu')
        model=data.get('model',n)
        length=data.get('length',CATALOG[n])
        if not isinstance(model,str) or not re.fullmatch(r'[A-Za-z0-9._:/-]{1,160}',model):
            raise ValueError('모델 ID 확인')
        if type(length)!=int or (remote and not 1024<=length<=262144) or (not remote and length!=CATALOG[n]):
            raise ValueError('문맥 길이 확인 · 사용자 모델은 1024~262144 정수, 고정 프로필은 기본값만 허용')
        if not remote and (model!=n or data.get('endpoint')):
            raise ValueError('고정 프로필 확인')
        endpoint='https://api.openai.com/v1/chat/completions' if n=='openai' else data.get('endpoint','')
        if remote:
            if not isinstance(endpoint,str) or SECRET.search(endpoint) or SECRET.search(model):
                raise ValueError('대상 주소와 모델 ID 확인')
            u=urlsplit(endpoint)
            if (not re.fullmatch(r'https?://[A-Za-z0-9.-]+(?::[0-9]+)?/[A-Za-z0-9._/-]+',endpoint)
                or not u.hostname or u.port==0 or '..' in u.path or
                (u.scheme!='https' and u.hostname!='127.0.0.1') or
                (n in ('cpu','gpu') and u.hostname!='127.0.0.1')):
                raise ValueError('HTTPS 전체 경로 또는 127.0.0.1 주소 필요')
        stream=data.get('stream',n=='openai')
        schema=data.get('schema',False)
        offload=data.get('offload',1 if n=='gpu' else 0)
        required=data.get('required_mib',0)
        if (type(stream)!=bool or type(schema)!=bool or any(type(v)!=int or v<0 for v in (offload,required))
                or offload>1000 or (offload and n!='gpu')):
            raise ValueError('기능 또는 장치 설정 오류')
        device={'cpu':'CPU','gpu':'NVIDIA','llama':'legacy','qlora-a':'NVIDIA','qlora-b':'NVIDIA',
                'openai':'remote','compatible':'endpoint'}.get(n,'none')
        timeout=data.get('timeout',300 if n in ('qlora-a','qlora-b','cpu') else 240)
        first=data.get('first_timeout',min(60,timeout) if type(timeout)==int else 60)
        why=data.get('why_output',768)
        if not (type(first)==type(timeout)==type(why)==int and 1<=first<=timeout<=600 and 96<=why<=4096):
            raise ValueError('첫 토큰·전체 시간 또는 설명 출력 한도 확인')
        return cls(n,model,endpoint,length,stream,schema,device,offload,required,why,timeout,first)

    def fit(self,resources):
        key='vram_mib' if self.device=='NVIDIA' else 'ram_mib'
        if self.device=='NVIDIA' and resources.get('gpu') is False:
            return '장치 없음'
        if not self.required_mib or key not in resources:
            return '미확인'
        return '부족' if resources[key]<self.required_mib else '입력 예산 충족'


class Memory:
    """소켓과 자격 증명 저장소에 접근하지 않는 결정적 시험 전송."""
    def __init__(self,*responses):
        self.responses=iter(responses)
        self.calls=[]

    def exchange(self,profile,body,key,timeout,check):
        self.calls.append((profile.endpoint,body))
        value=next(self.responses)
        if isinstance(value,Exception):
            raise value
        return value


class HTTP:
    def exchange(self,profile,body,key,timeout,check):
        require_execution()
        u=urlsplit(profile.endpoint)
        conn=(http.client.HTTPSConnection if u.scheme=='https' else http.client.HTTPConnection)(
            u.hostname,u.port,timeout=timeout)
        headers={'Content-Type':'application/json'}
        if key:
            headers['Authorization']='Bearer '+key
        stopped=threading.Event()
        def watch():
            while not stopped.wait(.1):
                try:check()
                except (TimeoutError,InterruptedError):
                    try:
                        if conn.sock:conn.sock.shutdown(socket.SHUT_RDWR)
                    except OSError:pass
                    return
        threading.Thread(target=watch,daemon=True).start()
        try:
            check()
            if getattr(self,'owner',None):
                conn.connect()
                if not self.owner.running:
                    raise ValueError('관리 서버가 종료되었습니다. 전송을 차단했습니다.')
            conn.request('POST',u.path,body,headers)
            response=conn.getresponse()
            check()
            yield response.status
            if response.status==200:
                total=0
                while True:
                    check()
                    line=response.readline(1048577)
                    if not line:
                        break
                    total+=len(line)
                    if total>4194304 or len(line)>1048576:
                        raise ValueError('응답 한도 초과')
                    yield line
        finally:
            stopped.set()
            conn.close()


class Provider:
    def __init__(self,root,data,transport=None):
        self.spec=p=Profile.parse(data)
        if p.name in ('llama','qlora-a','qlora-b'):
            raise ValueError('연구용 프로필은 호환되는 외부 개발 엔진에서 선택하세요.')
        self.instance=secrets.token_hex(16)
        self.transport=transport if type(transport) is Memory else HTTP()
        self.fake=type(self.transport) is Memory
        self.managed=None
        self.delegate=None
        self.recent=None
        if p.name=='fixture':
            from agent.ide.fixture import Fixture
            self.delegate=Fixture(root)

    def models(self):
        return [dict(name=k,length=v) for k,v in CATALOG.items()]

    def cancel(self,task):
        task.stop()

    def profile(self):
        p=self.spec
        simulated=self.fake or p.name in ('mock','fixture')
        caps=dict(stream=p.stream or p.name=='fixture',schema=p.schema,tools=False,
                  json=p.schema or simulated)
        state=dict(policy(),provider=p.name,engine=p.name,model=p.model,length=p.length,budget=min(p.length,32768),
                   device=p.device,endpoint=p.endpoint,transfer='요청별 승인 필요' if p.endpoint else '없음',
                   adapter='미적용',fixture=simulated,instance=self.instance,recent=self.recent,
                   capabilities=caps,configured=bool(p.endpoint),can_request=bool(p.endpoint and allowed()),ready=simulated or bool(self.recent and self.recent.get('stop')=='end' and allowed()),gpu=None,
                   connection='모의' if simulated else '최근 응답 수신' if self.recent and self.recent.get('stop')=='end' else '미확인')
        state.update(why_output=p.why_output,timeout=p.timeout,first_timeout=p.first_timeout)
        if p.name=='mock':
            state['capabilities']['json']=False
        if p.name in ('llama','qlora-a','qlora-b'):
            from agent.ide import models
            active=models.profile()
            state['ready']=active.get('engine')==p.name and bool(active.get('ready'))
            if state['ready']:
                state.update(active)
                state['connection']='연결됨'
                state['capabilities'].update(stream=True,schema=p.name=='llama',json=True)
        if self.managed:
            ready=allowed() and self.managed.ready()
            state.update(ready=ready,can_request=ready,managed=True,offload=p.offload,
                         actual_offload=self.managed.actual_offload,adapter=self.managed.adapter,
                         load_seconds=self.managed.load_seconds,
                         connection='모델 확인됨' if ready else '관리 서버 꺼짐 또는 연결 끊김')
        if p.name=='offline':
            state.update(execution_allowed=False,execution_reason='오프라인 모드 · 모델 실행 금지')
        return state

    state=profile

    def switch(self,*args):
        raise ValueError('공급자 메뉴에서 새 세션을 여세요.')

    def generate(self,task,instance,prompt,limit,timeout=None,*,output_format=None):
        task.check()
        p=self.spec
        timeout=p.timeout if timeout is None else min(p.timeout,timeout)
        if not p.endpoint and not self.delegate and p.name!='mock':
            require_execution()
            from agent.ide import models
            if not self.profile()['ready']:
                raise ValueError('선택한 로컬 모델 미연결')
            return models.generate(task,instance,prompt,limit,timeout,output_format=output_format,first_timeout=p.first_timeout)
        if instance!=self.instance or not 0<timeout<=600 or not 0<limit<=p.length:
            raise ValueError('세션 또는 출력 한도 오류')
        if not p.endpoint and len(prompt.encode())+limit>min(p.length,32768):
            raise ValueError('문맥 한도 초과')
        if self.delegate:
            return self.delegate.generate(task,instance,prompt,limit,timeout,output_format=output_format)
        if p.name=='mock':
            if output_format and output_format!='grammar':
                raise ValueError('모의 모델 구조화 출력 미지원')
            text=json.dumps({'tool':'done','arg':''}) if output_format else '모의 응답 · 근거 확인 불가'
            if not output_format:
                task.send('delta',text=text)
            return text,dict(input_tokens=0,generated=0,stop='mock')
        if not self.fake:
            require_execution()
        if output_format and not p.schema:
            raise ValueError('구조화 출력 미지원 · 이 모델의 JSON Schema 지원 여부를 확인하세요.')
        try:
            messages=json.loads(prompt)
        except ValueError:
            messages=None
        if not isinstance(messages,list):
            messages=[dict(role='user',content=prompt)]
        def payload(n):
            data=request_body(p.model,p.stream,messages,n,output_format,p.length<=2048)
            if self.managed and p.stream:
                return encode(dict(json.loads(data),stream_options={'include_usage':True}))
            return data
        body=payload(limit)
        configured=limit
        if len(body)+limit>min(p.length,32768):
            # 전송 동의 전에 실제 스키마와 JSON 이스케이프 비용을 차감한다.
            limit=min(limit,min(p.length,32768)-len(body))
            if limit<96:
                self.recent=dict(stop='input_overflow',body_bytes=len(body))
                raise ValueError('전송 본문과 출력 예약이 문맥 상한을 초과합니다.')
            body=payload(limit)
        # 직렬화 비용과 스키마도 포함한다. 공급자가 사용량을 누락해도 요청 상한을 지킨다.
        cost=len(body)+limit
        left=remaining.get()
        if cost>min(p.length,32768) or left is not None and cost>left:
            raise ValueError('전송 본문과 출력 예약이 문맥 또는 요청 상한을 초과합니다.')
        if left is not None:
            remaining.set(left-cost)
        self.recent=None
        if SECRET.search(prompt) or any(SECRET.search(str(m.get('content',''))) for m in messages):
            raise ValueError('민감 정보가 포함된 전송 차단')
        if not getattr(task,'preview_budget',None):
            task.preview_budget=dict(cost=len(body),unit='전송 바이트 상한',actual=limit,context=min(p.length,32768),configured=configured,
                first=p.first_timeout,timeout=timeout,files=[])
        try:key=task.transfer(p,body,self.fake)
        finally:task.preview_budget=None
        if self.managed:
            if not self.managed.ready():
                raise ValueError('관리 서버 연결 또는 모델 변경 · 전송 차단')
            key=self.managed.key
            self.transport.owner=self.managed
        if key and not re.fullmatch(r'[!-~]{1,4096}',key):
            raise ValueError('인증 형식 오류')
        if p.name=='openai' and not key:
            raise ValueError('자격 증명 필요')
        start=time.monotonic()
        first=None
        def check():
            task.check()
            elapsed=time.monotonic()-start
            if elapsed>=timeout:raise TimeoutError('전체 응답 시간 초과')
            if p.stream and first is None and elapsed>=p.first_timeout:raise TimeoutError('첫 토큰 시간 초과')
        try:
            check()
            rows=iter(self.transport.exchange(p,body,key,timeout,check))
            status=next(rows)
            if status!=200:
                raise ValueError({401:'인증 실패',403:'접근 거절',429:'사용량 제한'}.get(status,'서비스 응답 오류'))
            from agent.ide.models import Visible
            visible=Visible()
            sent=0
            parts=[]
            usage={}
            timings={}
            ended=False
            finish=False
            for line in rows:
                check()
                if not p.stream:
                    # 스트리밍을 사용하지 않으면 첫 토큰 시간은 관측 불가
                    parts.append(line.decode())
                    continue
                if not line.startswith(b'data:'):
                    continue
                line=line[5:].strip()
                if line==b'[DONE]':
                    ended=True
                    break
                chunk=parse(line.decode())
                if finish and chunk['choices']:raise ValueError('스트림 종료 후 추가 응답')
                if len(chunk['choices'])>1:raise ValueError('스트림 응답 개수 오류')
                usage=chunk.get('usage') or usage
                timings=chunk.get('timings') or timings
                for c in chunk['choices']:
                    token=c['delta'].get('content') or ''
                    if c.get('finish_reason') in ('length','content_filter'):
                        self.recent=dict(stop='output_incomplete',body_bytes=len(body))
                        raise ValueError('응답 미완료 · 출력 잘림 또는 중단')
                    if not isinstance(token,str):
                        raise ValueError('응답 형식 오류')
                    if token and first is None:first=time.monotonic()-start
                    if c.get('finish_reason') not in (None,'stop'):raise ValueError('응답 미완료 · 출력 잘림 또는 중단')
                    parts.append(visible.feed(token))
                    if not output_format:
                        joined=''.join(parts)
                        if SECRET.search(joined) or (key and key in joined):
                            raise ValueError('응답 검증 실패')
                        stop=len(joined)-max(64,len(key))
                        if stop>sent:
                            task.send('delta',text=joined[sent:stop])
                            sent=stop
                    finish|=c.get('finish_reason')=='stop'
                    ended|=finish
            check()
            if not p.stream:
                data=parse(''.join(parts))
                if len(data['choices'])!=1:raise ValueError('응답 개수 오류')
                choice=data['choices'][0]
                usage=data.get('usage') or {}
                timings=data.get('timings') or {}
                if choice.get('finish_reason') in ('length','content_filter'):
                    self.recent=dict(stop='output_incomplete',body_bytes=len(body))
                    raise ValueError('응답 미완료 · 출력 잘림 또는 중단')
                if choice.get('finish_reason','stop' if self.fake else None)!='stop':raise ValueError('응답 미완료 · 출력 잘림 또는 중단')
                text=choice['message']['content']
            elif not ended or output_format and not finish:
                raise ValueError('스트림 중단')
            else:
                text=''.join(parts)
            if not isinstance(text,str) or not text or SECRET.search(text) or (key and key in text):
                raise ValueError('응답 검증 실패')
            if not p.stream:
                text=visible.feed(text)
            if visible.depth or not text.strip():raise ValueError('응답 미완료 · 본문 없음')
            if output_format:
                text=encode(structured(text,output_format,small=p.length<=2048)).decode()
            else:
                task.send('delta',text=text[sent:])
            stats=dict(input_tokens=int(usage.get('prompt_tokens',len(prompt.encode()))),
                       generated=int(usage.get('completion_tokens',len(text.encode()))),
                       estimated=not bool(usage),ttft=first,body_bytes=len(body),reserved=limit,seconds=round(time.monotonic()-start,3),stop='end')
            if self.managed and isinstance(timings,dict):
                stats['decode_tps']=timings.get('predicted_per_second')
                stats['decode_ms']=timings.get('predicted_ms')
            self.recent=stats
            task.send('usage',stats=stats)
            return text,stats
        except InterruptedError:
            raise
        except TimeoutError as exc:
            phase='first_timeout' if p.stream and first is None and time.monotonic()-start<timeout else 'total_timeout'
            self.recent=dict(stop=phase)
            raise TimeoutError('첫 토큰 시간 초과' if phase=='first_timeout' else '전체 응답 시간 초과') from None
        except Invalid as exc:
            self.recent=dict(stop='invalid_json')
            raise ValueError('JSON 응답 오류 · '+exc.code) from None
        except (OSError,http.client.HTTPException):
            check()
            raise ValueError('네트워크 오류 · 재전송하지 않음') from None
        except (json.JSONDecodeError,TypeError,KeyError,IndexError,AttributeError,StopIteration,UnicodeError):
            raise ValueError('JSON 응답 오류') from None
