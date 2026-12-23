"""검증된 시스템 도구만 사용한다. 다른 실행 경로는 없다."""
from abc import ABC, abstractmethod
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import selectors
import subprocess
import time

WORKER=Path(__file__).with_name('worker.py').resolve()
COMMAND=['/usr/bin/unshare','--user','--map-user=65534','--map-group=65534','--keep-caps',
         '--net','--mount','--ipc','--uts','--pid','--fork','--kill-child=KILL','/usr/bin/python3','-IBS',str(WORKER)]
PROOF=b'QA7-READY\n'
MAX_OUTPUT=131072
MESSAGES={'blocked':'격리 초기화 또는 사전 검사 실패','timeout':'실행 시간 초과','output':'출력 상한 초과',
          'limit':'자원 제한 또는 강제 종료','invalid':'신뢰할 수 없는 결과 형식','cancel':'사용자 취소',
          'dependency':'의존성 또는 import 오류','collection':'테스트 수집 오류','empty':'테스트 미발견',
          'done':'수집 완료','ready':'격리 검사 통과','syntax':'Python 구문 오류','guard':'검증 기준 변경 차단',
          'incomplete':'불완전한 스냅샷','unsupported':'지원하지 않는 실행 환경'}


def digest(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=True,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def runtime():
    exe=Path('/usr/bin/python3').resolve()
    if str(exe) not in ('/usr/bin/python3.12','/usr/bin/python3.13'):
        return None
    std=Path('/usr/lib')/exe.name
    if not std.is_dir() or std.resolve()!=std or any(os.access(p,os.W_OK) or p.stat().st_mode&0o022 for p in (exe,std,*exe.parents,*std.parents)):
        return None
    return std


def environment():
    std=runtime()
    paths=[Path(x) for x in (COMMAND[0],'/usr/bin/python3','/lib/x86_64-linux-gnu/libseccomp.so.2',
                             std or '/usr/lib','/usr/lib/python3/dist-packages',WORKER,Path(__file__))]
    tools={name:Path('/usr/lib/python3/dist-packages',name,'__init__.py').is_file()
           for name in ('pytest','_pytest','mypy')}
    tools['ruff']=Path('/usr/bin/ruff').is_file()
    stamps=[(p.name,p.stat().st_ino,p.stat().st_mtime_ns,p.stat().st_size) if p.exists() else None for p in paths]
    return dict(engine='linux-ns-seccomp-'+(std.name if std else 'unsupported'),id=digest([COMMAND[:-1],platform.release(),tools,stamps]),
                tools=tools,limits=dict(cpu_s=4,wall_s=8,as_mib=384,source_mib=24,tmp_mib=8,children=0,output=MAX_OUTPUT))


def outcome(state,rows=None,**more):
    rows=rows or []
    return dict(state=state,message=MESSAGES[state],tests=rows,total=len(rows),
                counts={s:sum(t['status']==s for t in rows) for s in ('pass','fail','error','skip')},**more)


def parse(payload,files,runner):
    rows,state,problem,peak,cpu=json.loads(payload)
    if state not in ('done','collection','ready') or (state=='ready')!=(runner=='probe') or len(rows)>1000:
        raise ValueError
    if type(peak)!=int or not 0<=peak<=524288 or type(cpu) not in (float,int) or not 0<=cpu<=10:
        raise ValueError
    tests={}
    def issue(err):
        name,frames,detail=err
        if not re.fullmatch(r'[A-Za-z]{1,32}',name) or len(frames)>4:
            raise ValueError
        safe=[[p,n] for p,n in frames if p in files and type(n)==int and 0<n<=files[p].count('\n')+1]
        return dict(exception=name,frames=safe,message=detail if re.fullmatch(r'[-0-9. !=]{1,120}',detail) else name)
    for key,status,error in rows:
        if not re.fullmatch(r'[\w.:/\-\[\]]{1,240}',key) or key in tests or status not in ('pass','fail','error','skip'):
            raise ValueError
        if bool(error)!=(status in ('fail','error')):
            raise ValueError
        tests[key]=dict(name=key,status=status,issue=issue(error) if error else None)
    problems=[issue(problem)] if problem else []
    errors=problems+[t['issue'] for t in tests.values() if t['issue']]
    if any(e['exception'] in ('ModuleNotFoundError','ImportError') for e in errors):
        state='dependency'
    elif any(e['exception']=='MemoryError' for e in errors):
        state='limit'
    elif not tests and state=='done':
        state='empty'
    if problem and state=='done':
        raise ValueError
    return outcome(state,list(tests.values()),problems=problems,peak_kib=peak,cpu_s=cpu)


class Runner(ABC):
    @abstractmethod
    def run(self,files,tests,runner,**options):
        """스냅샷과 허용된 시험 목록으로 정제된 결과를 반환한다."""


class LinuxPython(Runner):
    def run(self,files,tests,runner,timeout=8,cancel=lambda:False):
        start=time.monotonic()
        try:
            result=self._execute(files,tests,runner,min(8,timeout),cancel)
        except KeyboardInterrupt:
            result=outcome('cancel')
        except (OSError,subprocess.SubprocessError):
            result=outcome('blocked')
        result['elapsed']=round(time.monotonic()-start,4)
        return result

    def _execute(self,files,tests,runner,timeout,cancel):
        if not runtime() or os.getuid()==0 or platform.machine()!='x86_64' or runner not in ('probe','unittest','pytest'):
            return outcome('unsupported')
        if any(p not in files or not p.endswith('.py') or p.startswith('-') for p in tests):
            return outcome('invalid')
        ns={k:os.readlink('/proc/self/ns/'+k) for k in ('user','net','pid','ipc','uts','mnt')}
        raw=json.dumps(dict(namespaces=ns,files=files,tests=tests,runner=runner),ensure_ascii=False).encode()
        if len(raw)>16<<20:
            return outcome('incomplete')
        deadline=time.monotonic()+timeout
        with selectors.DefaultSelector() as poll:
            proc=subprocess.Popen(COMMAND,env={'LC_ALL':'C.UTF-8','QAGENT_DISABLE_MODEL_EXECUTION':'1','QAGENT_ALLOW_MODEL_EXECUTION':'0','QAGENT_CPU_ONLY':'1','HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','OMP_NUM_THREADS':'1','MKL_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','CUDA_VISIBLE_DEVICES':'','NVIDIA_VISIBLE_DEVICES':'void'},cwd='/',start_new_session=True,
                                  stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
            report=bytearray()
            size=0
            try:
                poll.register(proc.stdin,selectors.EVENT_WRITE)
                for stream in (proc.stdout,proc.stderr):
                    poll.register(stream,selectors.EVENT_READ)
                offset=0
                while poll.get_map():
                    if cancel():
                        return outcome('cancel')
                    if time.monotonic()>=deadline:
                        return outcome('timeout')
                    for key,_ in poll.select(.05):
                        f=key.fileobj
                        if f is proc.stdin:
                            try:
                                offset+=os.write(f.fileno(),raw[offset:offset+4096])
                            except BrokenPipeError:
                                offset=len(raw)
                            if offset==len(raw):
                                poll.unregister(f)
                                f.close()
                            continue
                        buf=os.read(f.fileno(),8192)
                        if not buf:
                            poll.unregister(f)
                            continue
                        size+=len(buf)
                        if size>MAX_OUTPUT:
                            return outcome('output')
                        if f is proc.stderr:
                            report.extend(buf)
                rc=proc.wait(timeout=max(.1,deadline-time.monotonic()))
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                for stream in (proc.stdin,proc.stdout,proc.stderr):
                    stream.close()
        if not report.startswith(PROOF):
            return outcome('blocked')
        if rc:
            return outcome('timeout' if rc==124 else 'limit' if rc in (137,152,153,-9) else 'invalid')
        try:
            return parse(report[len(PROOF):],files,runner)
        except (ValueError,TypeError,IndexError,KeyError,RecursionError,OverflowError):
            return outcome('invalid')


def status():
    info=environment()
    probe=LinuxPython().run({},[],'probe')
    info.update(ready=probe['state']=='ready',message=probe['message'])
    return info
