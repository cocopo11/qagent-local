"""One explicitly granted native Windows session. No workspace settings or remote endpoint."""
import contextlib
import ctypes
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time

if __name__=='__main__':
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        raise SystemExit(2)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from agent.execution import require_execution
from agent.win_guard import DesktopReservation, GuardError, Reservation, protect, require_cuda
from agent.windows import pinned, relative
from agent.why import require

HOST='127.0.0.1'


def profile_of(config):
    profile=config.get('profile','cpu')
    require(profile in ('cpu','cuda'),'실행 방식을 확인하세요.')
    if profile=='cuda':
        require_cuda()
    return profile


def validate_backend(profile,libraries,parts):
    gpu_libs={p.name.lower() for p in libraries if p.name.lower().startswith(
        ('ggml-cuda','ggml-vulkan','ggml-hip','ggml-sycl','ggml-opencl'))}
    if profile=='cuda':
        from agent.model_catalog import QWEN4_PARTS
        require(gpu_libs=={'ggml-cuda.dll'} and parts==[digest for _,digest in QWEN4_PARTS],
                'CUDA 전용 llama.cpp와 고정 Qwen4 UD-Q4_K_XL 두 조각을 확인하세요.')
    else:
        require(not gpu_libs,'CPU 전용 llama.cpp 폴더를 선택하세요.')


def backend_args(profile):
    if profile=='cpu':
        return ['--device','none','-ngl','0']
    require(profile=='cuda','실행 방식 오류')
    # In b13435 common_log_default_callback maps llama's INFO placement line
    # to TRACE (4). The default threshold (3) silently drops our evidence.
    return ['--device','CUDA0','-ngl','24','--fit','off','--log-verbosity','4']


def offloaded(line):
    return bool(re.search(rb'\boffloaded 24/[0-9]+ layers to GPU\b',line))


def cuda_oom(line):
    """Match allocator failures, never an arbitrary 'out of memory' in model text."""
    return bool(re.search(
        rb'\bcudaErrorMemoryAllocation\b|'
        rb'\b(?:CUDA[0-9]*|cudaMalloc\w*|ggml_[a-z0-9_]*cuda\w*)\b[^\r\n]{0,160}'
        rb'(?:out of memory|failed to allocate|allocation failed)|'
        rb'\bfailed to allocate[^\r\n]{0,100}\bCUDA[0-9]*\b',line,re.I))


def shards(first):
    match=re.fullmatch(r'(.+)-00001-of-(\d{5})\.gguf',first.name,re.I)
    if not match:
        require(first.suffix.lower()=='.gguf' and not re.search(r'-\d+-of-',first.name,re.I),
                '단일 GGUF 또는 첫 조각을 선택하세요.')
        return [first]
    count=int(match[2])
    require(2<=count<=256,'분할 개수를 확인하세요.')
    return [first.with_name(f'{match[1]}-{i:05d}-of-{match[2]}'+first.suffix) for i in range(1,count+1)]


def secure_file(stack, path, root):
    require(path.is_absolute() and re.fullmatch('[A-Za-z]:', path.drive)
            and ctypes.windll.kernel32.GetDriveTypeW(path.anchor)==3
            and not path.is_relative_to(root), '프로젝트 밖의 로컬 고정 드라이브를 사용하세요.')
    relative(path.relative_to(path.anchor).as_posix())
    for parent in reversed(path.parents):
        if parent!=Path(path.anchor):
            stack.enter_context(pinned(parent,True))
    stack.enter_context(pinned(path,False,readonly=True))


def inspect_files(stack, config):
    require_execution()
    profile=profile_of(config)
    root=Path(config['folder'])
    pins=None
    if 'managed' in config:
        from agent.win_install import session_files
        exe,model,pins=session_files(stack,config,profile)
    else:
        exe,model=map(Path,(config['exe'],config['model']))
        if os.environ.get('LOCALAPPDATA'):
            from agent.win_install import STORE
            store=Path(os.environ['LOCALAPPDATA'])/'QAgentLocal'/STORE
            require(not any(p.is_relative_to(store) for p in (exe,model)),
                    '관리 파일은 모델 관리에서 검사 후 시작하세요.')
    require(exe.name.lower()=='llama-server.exe' and root.is_absolute(), 'llama-server.exe를 선택하세요.')
    secure_file(stack,exe,root)
    parts=shards(model)
    libraries=sorted(exe.parent.glob('*.dll'))
    require(len(libraries)<=128,'전용 llama.cpp 폴더를 선택하세요.')
    hashes={}
    for path in [exe,*libraries,*parts]:
        if path!=exe:
            secure_file(stack,path,root)
        h=sha256()
        with path.open('rb') as stream:
            if path in parts:
                require(stream.read(4)==b'GGUF','GGUF 헤더가 없습니다.')
                stream.seek(0)
            for buf in iter(lambda:stream.read(4<<20),b''):
                h.update(buf)
        hashes[str(path)]=h.hexdigest()
    if pins is not None:
        require(hashes==pins,'관리 모델 또는 실행 환경의 SHA-256이 다릅니다. 시작을 중단합니다.')
    require(len({hashes[str(p)] for p in parts})==len(parts),'중복 모델 조각입니다.')
    validate_backend(profile,libraries,[hashes[str(p)] for p in parts])
    return dict(profile=profile,exe=str(exe),model=str(model),binary=hashes[str(exe)],first=hashes[str(model)],
                parts=len(parts),libraries=len(libraries),dll_names=sorted(p.name.lower() for p in libraries),
                pin=sha256(json.dumps(hashes,sort_keys=True).encode()).hexdigest())


def tcp_table(family=socket.AF_INET):
    # TCP_TABLE_OWNER_PID_ALL. Return only to the in-process ownership checker.
    size=ctypes.c_ulong()
    get=ctypes.WinDLL('iphlpapi').GetExtendedTcpTable
    require(get(None,ctypes.byref(size),False,family,5,0)==122 and 4<=size.value<=16<<20,
            '로컬 연결 확인에 실패했습니다.')
    table=ctypes.create_string_buffer(size.value)
    require(get(table,ctypes.byref(size),False,family,5,0)==0,'로컬 연결 정보가 바뀌었습니다.')
    return table


def check_peer(peer,port,pid):
    table=tcp_table()
    ip=int.from_bytes(socket.inet_aton(HOST),'little')
    expected=(5,ip,socket.htons(port),ip,socket.htons(peer),pid)
    require(owns_connection(table,expected),'서버 소유권 확인 실패 · 전송을 차단했습니다.')


def owns_connection(table,expected):
    count=struct.unpack_from('<I',table)[0]
    return 4+count*24<=len(table) and any(
        struct.unpack_from('<6I',table,4+i*24)==expected for i in range(count))


def completion(messages,alias):
    require(type(messages) is list and len(messages)==2 and all(
            type(item) is dict and set(item)=={'role','content'} and item['role']==role
            and type(item['content']) is str and 0<len(item['content'].encode())<=20000
            for item,role in zip(messages,('system','user'))), '허용되지 않는 요청입니다.')
    return dict(model=alias,messages=messages,stream=False,max_tokens=2048,temperature=0,
                response_format={'type':'json_object'})


def answer(payload):
    require(type(payload) is dict and len(payload.get('choices',[]))==1, '서버 응답이 비어 있습니다.')
    entry=payload['choices'][0]
    content=entry['message'].get('content')
    require(entry.get('finish_reason')=='stop' and type(content) is str and len(content.encode())<=40000
            and not entry['message'].get('tool_calls'), '불완전한 응답입니다. 더 작은 함수를 선택하세요.')
    return content


class Session:
    def __init__(self,reservation=Reservation):
        self.reservation=reservation
        self.key=secrets.token_hex(32)
        self.alias='qagent-'+secrets.token_hex(10)
        self.child=None
        self.guard=None
        self.offload=threading.Event()
        self.oom=threading.Event()
        self.reader=None

    def drain(self):
        # Keep only flags. Never forward or store server output or prompts.
        with self.child.stderr as stream:
            while line:=stream.readline(8192):
                if offloaded(line):
                    self.offload.set()
                if cuda_oom(line):
                    self.oom.set()
                    # Interrupt a blocked HTTP read even if the allocator failed
                    # without producing an HTTP response. Only our Popen child.
                    with contextlib.suppress(OSError):
                        if self.child.poll() is None:
                            self.child.kill()
                    break

    def check_memory(self):
        if self.reader and self.reader.ident is not None and self.child.poll() is not None:
            # A failed child can exit just before its last stderr line is consumed.
            self.reader.join(timeout=1)
        if self.oom.is_set():
            raise GuardError('oom')

    def http(self,path,data=None,auth=True):
        require_execution()
        if self.guard:
            self.guard.check()
            self.check_memory()
        require(self.child and self.child.poll() is None, '서버가 종료됐습니다.')
        c=http.client.HTTPConnection(HOST,self.port,timeout=180 if data else 3)
        try:
            c.connect()
            c.auto_open=False
            check_peer(c.sock.getsockname()[1],self.port,self.child.pid)
            require(self.child.poll() is None,'서버가 종료됐습니다.')
            headers={'Content-Type':'application/json'}
            if auth:
                headers['Authorization']='Bearer '+self.key
            c.request('POST' if data else 'GET',path,json.dumps(data).encode() if data else None,headers)
            r=c.getresponse()
            if r.status!=200:
                if self.guard and r.status>=500 and cuda_oom(r.read(8192)):
                    self.oom.set()
                    raise GuardError('oom')
                return r.status,None
            body=r.read(1048577)
            require(len(body)<=1048576,'서버 응답 한도 초과')
            return r.status,json.loads(body)
        finally:
            c.close()

    def start(self,info):
        require_execution()
        profile=profile_of(info)
        gpu=profile=='cuda'
        require(sorted(p.name.lower() for p in Path(info['exe']).parent.glob('*.dll'))==info['dll_names'],
                '서버 폴더의 DLL 목록이 변경되었습니다.')
        protect()
        if gpu:
            self.guard=self.reservation()
            self.guard.start()
        with socket.socket() as listener:
            listener.bind((HOST,0))
            self.port=listener.getsockname()[1]
        env={k:os.environ[k] for k in ('SystemRoot','TEMP','TMP','WINDIR') if k in os.environ}
        env.update(PATH=str(Path(env['SystemRoot'])/'System32'),LLAMA_API_KEY=self.key,
                   CUDA_VISIBLE_DEVICES='0' if gpu else '',NVIDIA_VISIBLE_DEVICES='0' if gpu else 'void',
                   HF_HUB_OFFLINE='1')
        args=[info['exe'],'--host',HOST,'--port',str(self.port),'--alias',self.alias,'--no-webui',
              '--offline','--no-context-shift','--reasoning','off','-np','1','-c','16384',
              '-t','2',*backend_args(profile),'-m',info['model']]
        if self.guard:
            self.guard.check()
        self.child=subprocess.Popen(args,env=env,cwd=Path(info['exe']).parent,stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,stderr=subprocess.PIPE if gpu else subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        if self.guard:
            self.guard.watch(self.child)
            self.reader=threading.Thread(target=self.drain,daemon=True)
            self.reader.start()
        end=time.monotonic()+180
        while self.child.poll() is None and time.monotonic()<end:
            try:
                if self.http('/health')[0]==200:
                    break
            except (OSError,http.client.HTTPException):
                pass
            time.sleep(.4)
        else:
            raise ValueError('시작 실패 · 선택한 llama.cpp와 모델, 가용 메모리를 확인하세요.')
        require(self.http('/v1/models',auth=False)[0] in (401,403),'API 인증이 적용되지 않았습니다.')
        models=self.http('/v1/models')[1]
        props=self.http('/props')[1]
        require(models and any(m['id']==self.alias for m in models['data']) and props
                and Path(props['model_path'])==Path(info['model']), '모델 경로나 이름이 다릅니다.')
        if gpu:
            self.smoke()
        return dict(endpoint=f'{HOST}:{self.port}',alias=self.alias,profile=profile)

    def smoke(self):
        require(self.offload.wait(2),'GPU 레이어 배치를 확인하지 못했습니다.')
        status,row=self.http('/v1/chat/completions',dict(model=self.alias,stream=False,
            messages=[dict(role='user',content='Reply with 1')],max_tokens=1,temperature=0))
        require(status==200 and row and row.get('usage',{}).get('completion_tokens')==1 and
                len(row.get('choices',[]))==1 and row['choices'][0].get('finish_reason') in ('stop','length'),
                'GPU 1토큰 시험 추론에 실패했습니다.')
        self.guard.check()

    def ask(self,messages):
        status,row=self.http('/v1/chat/completions',completion(messages,self.alias))
        require(status==200,'모델 요청 실패 · 문맥과 출력 형식 지원 여부를 확인하세요.')
        return dict(answer=answer(row))

    def close(self):
        try:
            if self.child and self.child.poll() is None:
                self.child.kill()
                self.child.wait(timeout=5)
        finally:
            if self.guard:
                self.guard.close()

    def serve(self,info):
        try:
            reply=self.start(info)
            while True:
                self.check_memory()
                if self.guard:
                    self.guard.check()
                print(json.dumps(reply),flush=True)
                reply=self.ask(receive())
        except Exception:
            # Translate a load failure or broken connection caused by CUDA OOM.
            self.check_memory()
            raise


def receive():
    raw=sys.stdin.buffer.readline(131073)
    if not raw:
        raise EOFError
    require(raw.endswith(b'\n') and len(raw)<=131072,'입력 한도 초과')
    return json.loads(raw)


def main():
    require_execution()
    require(os.environ.get('QAGENT_GPU_DIAGNOSTIC')!='1','진단 중에는 모델을 시작할 수 없습니다.')
    require(sys.platform=='win32' and sys.maxsize>2**32,'Windows x64 전용입니다.')
    with contextlib.ExitStack() as stack:
        info=inspect_files(stack,receive())
        print(json.dumps(info),flush=True)
        approval={'start':info['pin'],'profile':info['profile']}
        if info['profile']=='cuda':
            approval['gpuPolicy']='desktop-v1'
        require(receive()==approval,'시작 승인을 확인하세요.')
        # Only this approved extension exchange selects the desktop policy.
        with contextlib.closing(Session(DesktopReservation)) as session:
            session.serve(info)


if __name__=='__main__':
    try:
        main()
    except EOFError:
        pass
    except GuardError as exc:
        print(json.dumps({'gpuBlock':exc.report}),flush=True)
    except Exception as exc:
        message=str(exc) if type(exc) is ValueError else 'Windows 모델 세션을 종료했습니다. 경로와 서버 상태를 확인하세요.'
        print(json.dumps({'error':message}),flush=True)
