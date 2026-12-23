"""Linux child owned by one stdio session. Never adopt, signal or trust a PID from disk."""
import fcntl
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time

from agent.execution import require_execution
from agent.pinned import FILES, MODEL_DOC

HOST='127.0.0.1'
PORT=8080
MIB=1024**2


def query(field):
    require_execution()
    return subprocess.check_output(['nvidia-smi','--query-'+field,'--format=csv,noheader,nounits'],
        env={'PATH':'/usr/bin:/bin:/usr/lib/wsl/lib'},text=True,timeout=6,stderr=subprocess.DEVNULL).strip()


def hardware():
    require_execution()
    mem=Path('/proc/meminfo').read_text()
    def mib(key):
        return int(re.search(r'(?m)^'+key+r':\s+(\d+)',mem)[1])//1024
    cpu=next((s.partition(':')[2].strip() for s in Path('/proc/cpuinfo').read_text().splitlines()
              if s.startswith('model name')),'CPU')
    result=dict(cpu=cpu,threads=os.cpu_count(),ram=mib('MemTotal'),available=mib('MemAvailable'),gpu=None)
    try:
        name,total,used,free,util,driver=query('gpu=name,memory.total,memory.used,memory.free,utilization.gpu,driver_version').split(',')
        result.update(gpu=name,vram=int(total),used=int(used),free=int(free),util=int(util),driver=driver.strip())
    except (OSError,subprocess.SubprocessError,ValueError):
        pass
    return result


def recommendation(resources,size,pinned,context):
    """A measured profile or a conservative starting point, never a capacity guarantee."""
    free=resources.get('free',0)
    ram=resources['available']
    weight=(size+MIB-1)//MIB
    reserve=3072+context//8
    known=(pinned and size==MODEL_DOC['total'] and 'RTX 5090' in (resources['gpu'] or '')
           and free>=27000 and ram>=11000 and context<=16384)
    if known:
        return dict(offload=99,reason='RTX 5090 · Qwen4 b13435의 전체 레이어 요청값. 실제 배치는 서버에서 조정합니다.')
    if pinned and free<27000:
        return dict(offload=None,reason='고정 모델은 GPU 시작 전 여유 27000 MiB가 필요합니다. 다른 모델을 검토하세요.')
    if free>reserve:
        fraction=min(1,(free-reserve)/weight)
        if ram>=max(4096,weight*(1-fraction)+2048):
            # 41 blocks on this revision. Do not invent a layer count for an arbitrary GGUF.
            layers=99 if fraction==1 else int(41*fraction) if pinned else 1
            if layers:
                return dict(offload=layers,reason='미검증 GPU 추정 · 문맥과 버퍼 여유를 뺀 시작값입니다. 부족하면 줄이세요.')
    if ram>weight+reserve:
        return dict(offload=0,reason='미검증 CPU 후보 · RAM 추정치만 충족합니다.')
    return dict(offload=None,reason='메모리 여유 또는 장치 정보 부족 · 더 작은 모델이나 짧은 문맥을 검토하세요.')


def lock_file(path):
    if path.resolve()!=path:
        raise ValueError('잠금 경로 링크 거부')
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW,0o600)
    try:
        if os.fstat(fd).st_uid!=os.getuid() or not os.path.samestat(os.fstat(fd),path.stat()):
            raise ValueError('잠금 파일 소유권 확인 필요')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def guard(pinned=False):
    info=hardware()
    if not info['gpu']:
        raise ValueError('단일 NVIDIA GPU와 드라이버를 확인하세요. CPU로 자동 전환하지 않습니다.')
    try:
        busy=query('compute-apps=pid')
    except (OSError,subprocess.SubprocessError):
        raise ValueError('GPU 점유 상태를 확인하지 못했습니다.') from None
    if (busy or info['used']>=5500 or info['util']>=20 or
            pinned and info['free']<27000 or shutil.disk_usage('.').free<=15*1024**3):
        raise ValueError('GPU 점유 또는 여유 공간 부족 · 다른 작업을 그대로 두고 중단합니다.')
    return info


def check_port():
    try:
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
            sock.bind((HOST,PORT))
            sock.listen(1)
    except OSError:
        raise ValueError('127.0.0.1:8080 사용 중 · 기존 서버는 호환 서버 연결에서 선택하세요.') from None


def error_message(tail):
    if re.search(r'out of memory|failed to allocate|cuda.*alloc|cannot allocate|bad_alloc',tail,re.I):
        return '메모리 부족 · 문맥 길이와 GPU 레이어 수를 줄이거나 작은 모델을 선택하세요.'
    if re.search('bind|address already in use',tail,re.I):
        return '포트 충돌 · 기존 서버를 종료하지 않았습니다.'
    if 'shared libraries' in tail:
        return 'llama.cpp 공유 라이브러리와 CUDA 런타임 경로를 확인하세요.'
    return 'llama-server 시작 실패 · 실행 권한, 지원 빌드, 모델 형식과 메모리를 확인하세요.'


def stamp(path):
    s=path.stat()
    return path.resolve(),s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns


def validate_config(config,root,check):
    from agent.provider_cli import inspect,arguments
    from agent.gguf import parts
    spec=inspect(config)
    binary=Path(config['binary']['path'])
    if binary.name!='llama-server' or not os.access(binary,os.X_OK) or ':' in str(binary):
        raise ValueError('실행 권한이 있는 Linux llama-server 파일을 선택하세요.')
    assets=[binary]+[Path(r['path']) for k in ('gguf','adapter') if k in config for r in parts(config[k])]
    if any(path.is_relative_to(root) or path.resolve().is_relative_to(root) for path in assets):
        raise ValueError('프로젝트 밖의 리소스를 선택하세요.')
    from agent.runtime_install import verified,SOURCE,PAYLOAD
    runtime=None
    if config['binary']['source']==SOURCE or '.qagent-runtime' in binary.parts:
        runtime=binary.parent
        if not verified(runtime,check):
            raise ValueError('관리 실행 환경 손상 · 실행 환경 설치로 복구하세요.')
        assets.extend([runtime]+[runtime/name for name in PAYLOAD])
    before={path:stamp(path) for path in assets}
    args=arguments(config,check)
    if any(stamp(path)!=s for path,s in before.items()):
        raise ValueError('검사 중 파일 변경')
    pinned=[r['sha256'] for r in parts(config['gguf'])]==[f['sha256'] for f in FILES]
    return spec,args,before,pinned


class Managed:
    def __init__(self):
        self.child=None
        self.locks=[]
        self.key=''
        self.load_seconds=None
        self.tail=''
        self.log_thread=None
        self.actual_offload=None
        self.adapter='미적용'

    @property
    def running(self):
        return self.child is not None and self.child.poll() is None

    def stop(self):
        child=self.child
        if self.running:
            child.terminate()
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=5)
        if self.log_thread:
            self.log_thread.join(timeout=1)
        self.child=self.log_thread=None
        self.key=self.tail=''
        self.actual_offload=None
        self.adapter='미적용'
        self.load_seconds=None
        while self.locks:
            os.close(self.locks.pop())

    def read_log(self,stream):
        with stream:
            while line:=stream.readline(4096):
                text=line.decode(errors='replace')
                match=re.search(r'offloaded (\d+/\d+) layers',text)
                if match:
                    self.actual_offload=match[1]
                self.tail=(self.tail+text)[-16384:]

    def get(self,path):
        require_execution()
        conn=http.client.HTTPConnection(HOST,PORT,timeout=2)
        try:
            conn.request('GET',path,headers={'Authorization':'Bearer '+self.key})
            r=conn.getresponse()
            if r.status!=200:
                return None
            return json.loads(r.read(1024*1024))
        finally:
            conn.close()

    def ready(self):
        if not self.running:
            return False
        try:
            if (self.get('/health') or {}).get('status')!='ok':
                return False
            models=self.get('/v1/models')
            props=self.get('/props')
            if (not models or not props or self.model not in {x['id'] for x in models['data']}
                    or props.get('model_path')!=self.path):
                raise RuntimeError('실제 서버 모델 경로 또는 ID 불일치 · 전송을 차단했습니다.')
            return self.running
        except (OSError,http.client.HTTPException,json.JSONDecodeError,KeyError,TypeError,AttributeError):
            return False

    def start(self,prepared,task):
        require_execution()
        if self.running:
            raise ValueError('이미 실행 중입니다. 재시작을 선택하세요.')
        self.stop()
        spec,args,stamps,pinned=prepared
        if spec.name=='gpu' and not spec.offload:
            raise ValueError('GPU 레이어 수를 1 이상으로 설정하거나 CPU 프로필을 선택하세요.')
        check_port()
        private=Path('/tmp')/f'qagent-local-{os.getuid()}'
        private.mkdir(mode=0o700,exist_ok=True)
        if private.resolve()!=private or private.stat().st_uid!=os.getuid() or private.stat().st_mode&0o077:
            raise ValueError('사용자 전용 잠금 폴더 필요')
        try:
            if spec.name=='gpu':
                state=Path.home()/'.local/state'
                state.mkdir(mode=0o700,parents=True,exist_ok=True)
                self.locks.append(lock_file(state/'rtx5090.lock'))
            self.locks.append(lock_file(private/'model.lock'))
            if spec.name=='gpu':
                guard(pinned)
                pattern=('[i]nkling.*(train|finetun)|[t]orchrun|[o]cr.*train|[l]lama-server|'
                         '[o]llama runner|[v]llm serve|[p]ython[0-9.]* .*[/ ](train|finetune)[._-]')
                if subprocess.run(['/usr/bin/pgrep','-f',pattern],stdout=subprocess.DEVNULL,timeout=5).returncode!=1:
                    raise ValueError('다른 모델 작업 또는 점유 검사 오류 · 기존 프로세스는 변경하지 않습니다.')
            task.progress('127.0.0.1:8080 · 모델 로딩 중')
            if any(stamp(path)!=s for path,s in stamps.items()):
                raise ValueError('실행 전 모델 또는 실행 파일 변경')
            self.path=args[args.index('-m',8)+1]
            if '--lora' in args[10:]:
                self.adapter='사용자 GGUF · 호환성 미확인'
            self.model=spec.model
            self.key=secrets.token_hex(32)
            env=dict(PATH='/usr/bin:/bin',HOME=str(Path.home()),LLAMA_API_KEY=self.key,
                     LD_LIBRARY_PATH=f'{Path(args[0]).parent}:/usr/local/cuda-12.8/lib64:/usr/lib/wsl/lib',
                     CUDA_VISIBLE_DEVICES='0' if spec.name=='gpu' else '')
            cmd=args+['-np','1','--no-context-shift','--cache-ram','0','--reasoning','off',
                      '--temp','0','--seed','3407','-fa','on']
            # Linux parent-death signal also covers a killed extension bridge.
            wrapper=('import ctypes,os,sys;rc=ctypes.CDLL(None).prctl(1,9,0,0,0);'
                     'os._exit(1) if rc or os.getppid()!=int(sys.argv[1]) else os.execv(sys.argv[2],sys.argv[2:])')
            start=time.monotonic()
            self.child=subprocess.Popen([sys.executable,'-IBS','-c',wrapper,str(os.getpid()),*cmd],
                env=env,cwd=private,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,pass_fds=tuple(self.locks))
            self.log_thread=threading.Thread(target=self.read_log,args=(self.child.stderr,),daemon=True)
            self.log_thread.start()
            while self.running:
                task.check()
                if time.monotonic()-start>spec.timeout:
                    raise TimeoutError('모델 로딩 시간 초과 · 저장 장치와 메모리, 제한 시간을 확인하세요.')
                if self.ready():
                    if any(stamp(path)!=s for path,s in stamps.items()):
                        raise ValueError('로딩 중 리소스 변경')
                    self.load_seconds=round(time.monotonic()-start,3)
                    return
                time.sleep(.25)
            self.log_thread.join(1)
            raise ValueError(error_message(self.tail))
        except BlockingIOError:
            self.stop()
            raise ValueError('다른 프로세스가 모델 또는 GPU를 사용 중입니다.') from None
        except BaseException:
            self.stop()
            raise


def handle(service,op,p,task):
    from agent.pinned import manage
    from agent.providers import Provider,Profile
    require_execution()
    task.check()
    if op=='hardware':
        r=hardware()
        size=p.get('size',MODEL_DOC['total'])
        ctx=p.get('context',16384)
        if not (type(size)==type(ctx)==int and 0<size<2**63 and 1024<=ctx<=262144):
            raise ValueError('모델 크기 또는 문맥 길이 오류')
        return dict(r,**recommendation(r,size,p.get('pinned',True),ctx))
    action=p['action']
    if op=='catalogAction':
        base=Path(p['base'])
        if not base.is_absolute() or base.resolve()!=base or base.is_relative_to(service.root):
            raise ValueError('프로젝트 밖의 저장 위치가 필요합니다.')
        if action not in ('status','runtimeStatus'):
            task.confirm_local(op,p)
        if action in ('runtimeStatus','runtimeInstall'):
            from agent.runtime_install import manage as runtime
            return runtime(base,service.root,action,task)
        return manage(base,action,task)

    provider=service.models
    if action=='connectionTest':
        spec=provider.spec
        if (spec.name!='compatible' or p.get('endpoint')!=spec.endpoint or p.get('model')!=spec.model
                or not re.fullmatch(r'http://127[.]0[.]0[.]1(?::[0-9]+)?/v1/chat/completions',spec.endpoint)):
            raise ValueError('로컬 호환 서버만 연결 검사 가능 · 다른 주소는 첫 요청에서 별도 동의 후 확인하세요.')
        task.confirm_local(op,p)
        from urllib.parse import urlsplit
        conn=http.client.HTTPConnection(HOST,urlsplit(spec.endpoint).port or 80,timeout=5)
        try:
            conn.request('GET','/v1/models')
            reply=conn.getresponse()
            if reply.status!=200 or spec.model not in {x['id'] for x in json.loads(reply.read(1048576))['data']}:
                raise ValueError('모델 ID 또는 서버 응답을 확인하세요.')
            return dict(connected=True,model=spec.model)
        except (OSError,KeyError,TypeError,json.JSONDecodeError,http.client.HTTPException):
            raise ValueError('연결 실패 · 서버 상태와 로컬 주소, 인증 필요 여부를 확인하세요.') from None
        finally:
            conn.close()
    if not isinstance(provider,Provider) or provider.spec.name not in ('cpu','gpu'):
        raise ValueError('먼저 CPU 또는 GPU 로컬 프로필을 선택하세요.')
    if action not in ('verify','start','restart','stop'):
        raise ValueError('관리 동작 오류')
    server=provider.managed
    if not server:
        raise ValueError('로컬 서버 관리 세션 필요')
    if action=='start' and server.running:
        raise ValueError('이미 관리 중입니다.')
    if action!='stop':
        config=p['config']
        if Profile.parse(config['profile'])!=provider.spec:
            raise ValueError('프로필 변경 · 다시 선택하세요.')
        if action!='verify':
            task.confirm_local(op,p)
        task.progress('실행 파일과 모든 조각의 SHA-256 확인 중')
        prepared=validate_config(config,service.root,task.check)
        task.check()
        if action=='verify':
            return dict(verified=True,pinned=prepared[-1])
    if action in ('restart','stop'):
        server.stop()
    provider.recent=None
    provider.instance=secrets.token_hex(16)
    if action!='stop':
        server.start(prepared,task)
    row=provider.profile()
    service.bind(row)
    return row
