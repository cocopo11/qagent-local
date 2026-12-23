"""Session-only client for an existing, user-selected Windows llama.cpp process."""
import contextlib
import ctypes as c
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import re
import socket
import struct
import sys

if __name__=='__main__':
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        raise SystemExit(2)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from agent.execution import require_execution
from agent.repository.explorer import SECRET
from agent.win_guard import Reservation, GuardError, protect
from agent.win_model import HOST, answer, check_peer, completion, receive, secure_file, tcp_table


class Denied(ValueError):
    """Only constant, local messages are eligible for display."""


def ensure(ok,message):
    if not ok:
        raise Denied(message)


def permission():
    require_execution()
    ensure(sys.platform=='win32' and sys.maxsize>2**32 and
           os.environ.get('QAGENT_ATTACH_ONLY')=='1' and os.environ.get('QAGENT_GPU_DIAGNOSTIC')=='0'
           and os.environ.get('QAGENT_ALLOW_GPU')=='0' and os.environ.get('CUDA_VISIBLE_DEVICES')==''
           and os.environ.get('NVIDIA_VISIBLE_DEVICES')=='void','기존 서버 전용 세션을 확인하세요.')


class ClientLease(Reservation):
    """Acquire the same WSL lock without enabling a CUDA launcher in this process."""
    def _permission(self):
        permission()


def validate(config):
    ensure(type(config) is dict and set(config)=={'folder','exe','port','alias'},
           '로컬 서버 설정을 다시 확인하세요.')
    ensure(type(config['port']) is int and 1024<=config['port']<=65535,'포트 번호를 확인하세요.')
    ensure(type(config['alias']) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,127}',config['alias'])
           and not SECRET.search(config['alias']),'서버의 모델 별칭을 확인하세요.')
    ensure(all(type(config[k]) is str and config[k] for k in ('folder','exe')),'서버 파일을 선택하세요.')


def listeners(table,ipv6=False):
    # MIB_TCPROW_OWNER_PID / MIB_TCP6ROW_OWNER_PID. Network byte order for the port.
    layout=struct.Struct('<16sII16sIIII' if ipv6 else '<6I')
    count=struct.unpack_from('<I',table)[0]
    ensure(4+count*layout.size<=len(table),'포트 소유자 목록을 확인할 수 없습니다.')
    for i in range(count):
        row=layout.unpack_from(table,4+i*layout.size)
        if ipv6:
            ip,_,port,_,_,_,state,pid=row
        else:
            state,ip,port,_,_,pid=row
        if state==2:
            yield ip,socket.ntohs(port & 65535),pid


def owner(port):
    bindings=[(ip,pid) for ip,p,pid in listeners(tcp_table()) if p==port]
    ensure(len(bindings)==1 and bindings[0][0]==int.from_bytes(socket.inet_aton(HOST),'little')
           and bindings[0][1]>0 and not any(p==port for _,p,_ in listeners(tcp_table(socket.AF_INET6),True)),
           '지정한 포트에서 127.0.0.1에만 바인딩한 서버 한 개가 필요합니다.')
    return bindings[0][1]


def same_user(kernel,process):
    adv=c.WinDLL('advapi32')
    with contextlib.ExitStack() as handles:
        def user(handle):
            token=c.c_void_p()
            ensure(adv.OpenProcessToken(handle,8,c.byref(token)),'계정 확인 권한이 없습니다.')
            handles.callback(kernel.CloseHandle,token)
            data=c.create_string_buffer(4096)
            size=c.c_uint32()
            ensure(adv.GetTokenInformation(token,1,data,c.sizeof(data),c.byref(size)),'사용자 계정을 확인할 수 없습니다.')
            return data
        a,b=user(c.c_void_p(-1)),user(process)
        return bool(adv.EqualSid(c.c_void_p.from_buffer(a),c.c_void_p.from_buffer(b)))


class Peer:
    """Retain a read/synchronize handle. This class has no process termination rights."""
    def __init__(self,stack,port,exe):
        self.port=port
        self.pid=owner(port)
        kernel=self.kernel=c.WinDLL('kernel32')
        kernel.OpenProcess.restype=c.c_void_p
        self.handle=c.c_void_p(kernel.OpenProcess(0x101000,False,c.c_uint32(self.pid)))
        ensure(self.handle.value,'실행 중인 서버의 소유권을 확인할 수 없습니다.')
        stack.callback(kernel.CloseHandle,self.handle)
        name=c.create_unicode_buffer(32768)
        size=c.c_uint32(len(name))
        ensure(kernel.QueryFullProcessImageNameW(self.handle,0,name,c.byref(size)) and
               Path(name.value)==exe and same_user(kernel,self.handle),
               '선택한 서버 파일 또는 Windows 사용자와 포트 소유자가 다릅니다.')
        self.check()

    def check(self):
        ensure(owner(self.port)==self.pid and self.kernel.WaitForSingleObject(self.handle,0)==258,
               '기존 서버가 종료되거나 포트 소유자가 바뀌었습니다. 다시 연결하세요.')


def inspect(stack,config):
    permission()
    validate(config)
    exe,folder=Path(config['exe']),Path(config['folder'])
    ensure(folder.is_absolute() and exe.name.lower()=='llama-server.exe',
           '프로젝트 밖의 llama-server.exe를 선택하세요.')
    secure_file(stack,exe,folder)
    with exe.open('rb') as stream:
        binary=sha256()
        for block in iter(lambda:stream.read(4<<20),b''):
            binary.update(block)
    peer=Peer(stack,config['port'],exe)
    pin=sha256(json.dumps([config,binary.hexdigest()],sort_keys=True).encode()).hexdigest()
    return peer,dict(profile='attach',pin=pin,binary=binary.hexdigest())


def consume_approval(request,pin):
    ensure(type(request) is dict and set(request)=={'attach','key'} and request['attach']==pin,
           '서버 연결 승인을 다시 확인하세요.')
    key=request.pop('key')
    ensure(type(key) is str and ',' not in key and re.fullmatch(r'[!-~]{16,256}',key),
           '서버 전용 인증 키 형식을 확인하세요.')
    return key


class Client:
    def __init__(self,peer,lease,alias,key):
        self.peer=peer
        self.lease=lease
        self.alias=alias
        self.key=key
        self.model=None

    def check(self):
        permission()
        self.lease.check()
        self.peer.check()

    def exchange(self,path,body=None,*,auth=True):
        self.check()
        conn=http.client.HTTPConnection(HOST,self.peer.port,timeout=180 if body else 5)
        try:
            conn.connect()
            conn.auto_open=False
            check_peer(conn.sock.getsockname()[1],self.peer.port,self.peer.pid)
            self.check()
            headers={'Content-Type':'application/json','Connection':'close'}
            if auth:
                headers['Authorization']='Bearer '+self.key
            conn.request('POST' if body else 'GET',path,json.dumps(body).encode() if body else None,headers)
            response=conn.getresponse()
            if response.status!=200:
                return response.status,None
            raw=response.read(1048577)
            ensure(len(raw)<=1048576 and self.key.encode() not in raw,'서버 응답 형식 또는 크기를 확인하세요.')
            result=json.loads(raw)
            self.check()
            return 200,result
        finally:
            conn.close()

    def identify(self):
        status,info=self.exchange('/v1/models')
        ensure(status==200 and type(info) is dict and type(info.get('data')) is list
               and len(info['data'])==1 and type(info['data'][0]) is dict
               and info['data'][0].get('id')==self.alias,
               '인증 키와 단일 모델 서버의 별칭을 확인하세요.')
        status,props=self.exchange('/props')
        ensure(status==200 and type(props) is dict and props.get('model_alias')==self.alias
               and type(props.get('model_path')) is str and props['model_path'].lower().endswith('.gguf')
               and not props.get('is_sleeping'),'로드된 단일 GGUF 모델을 확인하세요.')
        return props['model_path']

    def connect(self):
        status,_=self.exchange('/v1/models',auth=False)
        ensure(status in (401,403),'인증이 필요한 llama.cpp 서버만 연결할 수 있습니다.')
        self.model=self.identify()
        return dict(profile='attach',endpoint=f'{HOST}:{self.peer.port}',alias=self.alias)

    def ask(self,messages):
        body=completion(messages,self.alias)
        ensure(self.model and self.identify()==self.model,'연결한 모델이 바뀌었습니다. 다시 연결하세요.')
        status,result=self.exchange('/v1/chat/completions',body)
        ensure(status==200 and type(result) is dict and result.get('model',self.alias)==self.alias,
               '모델의 응답과 서버 상태를 확인하세요.')
        text=answer(result)
        ensure(self.key not in text and not SECRET.search(text),'민감한 응답을 차단했습니다.')
        self.check()
        return dict(answer=text)


def main():
    permission()
    with contextlib.ExitStack() as stack:
        config=receive()
        peer,info=inspect(stack,config)
        print(json.dumps(info),flush=True)
        key=consume_approval(receive(),info['pin'])
        permission()
        protect()
        lease=stack.enter_context(contextlib.closing(ClientLease()))
        lease.acquire()
        client=Client(peer,lease,config['alias'],key)
        print(json.dumps(client.connect()),flush=True)
        while True:
            print(json.dumps(client.ask(receive())),flush=True)


if __name__=='__main__':
    try:
        main()
    except EOFError:
        pass
    except GuardError:
        print(json.dumps({'error':'WSL2 공유 잠금 또는 작업 검사 실패로 연결을 중단했습니다.'}),flush=True)
    except Denied as error:
        print(json.dumps({'error':str(error)}),flush=True)
    except Exception:
        print(json.dumps({'error':'기존 서버 연결을 중단했습니다. 권한, 선택한 파일, 포트와 서버 상태를 확인하세요.'}),flush=True)
