"""Windows CUDA preflight and a lease on the default WSL2 user's existing GPU lock."""
import ctypes
import os
import struct
import time
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading


def acquire_linux_lock(path):
    import fcntl
    import stat
    if path.resolve()!=path:
        raise ValueError('lock link')
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_APPEND|os.O_NOFOLLOW|os.O_NONBLOCK,0o600)
    try:
        st=os.fstat(fd)
        if not (stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and st.st_nlink==1
                and os.path.samestat(st,path.stat())):
            raise ValueError('lock ownership')
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return fd
    except BaseException:
        os.close(fd)
        raise


def lease():
    import platform
    if not (sys.platform=='linux' and 'wsl2' in platform.release().lower() and os.getuid()!=0
            and sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode
            and sys.stdin.buffer.readline(10)==b'lock\n'):
        raise SystemExit(2)
    state=Path.home()/'.local/state'
    if state.resolve()!=state:
        raise ValueError('unsafe state')
    state.mkdir(mode=0o700,parents=True,exist_ok=True)
    fd=acquire_linux_lock(state/'rtx5090.lock')
    try:
        pattern=('[i]nkling.*(train|finetun)|[t]orchrun|[o]cr.*train|[l]lama-server|'
                 '[o]llama runner|[v]llm serve|[p]ython[0-9.]* .*[/ ](train|finetune)[._-]')
        code=subprocess.run(['/usr/bin/pgrep','-f',pattern],stdout=subprocess.DEVNULL,timeout=5).returncode
        if code!=1:
            print('busy' if code==0 else 'scan',flush=True)
            return
        print('locked',flush=True)
        sys.stdin.buffer.read(1)
    finally:
        os.close(fd)


if __name__=='__main__':
    try:
        lease()
    except BlockingIOError:
        print('conflict',flush=True)
    except (OSError,ValueError,subprocess.SubprocessError):
        print('failed',flush=True)
    raise SystemExit(0)


from agent.execution import require_execution
from agent.why import require


def protect():
    # Assign this coordinator before spawning. No child inherits the job handle.
    from ctypes import wintypes as w
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.CreateJobObjectW.restype=w.HANDLE
    job=w.HANDLE(kernel.CreateJobObjectW(None,None))
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION on x64, BasicLimitInformation.LimitFlags.
    limits=ctypes.create_string_buffer(144)
    struct.pack_into('I',limits,16,0x2000)
    require(job.value and kernel.SetInformationJobObject(job,9,limits,len(limits))
            and kernel.AssignProcessToJobObject(job,w.HANDLE(-1)), 'Windows 작업 종료 보호를 설정할 수 없습니다.')
    kernel.CreateMutexW.restype=w.HANDLE
    ctypes.set_last_error(0)
    mutex=kernel.CreateMutexW(None,True,'Local\\QAgentLocalManagedServer22')
    require(mutex and ctypes.get_last_error()!=183, '다른 창의 모델 실행 또는 GPU 진단을 먼저 종료하세요.')


class GuardError(ValueError):
    """Only fixed reason codes and aggregate measurements may cross the pipe."""
    def __init__(self,reason,snapshot=None):
        super().__init__(reason)
        self.report=snapshot if snapshot is not None else dict(at=int(time.time()),reasons=[reason])


def assess(device,apps,ram,disk):
    fields=[item.strip() for item in device.strip().split(',')]
    if len(fields)!=5 or 'RTX 5090' not in fields[0] or '\n' in device.strip():
        raise GuardError('device')
    if not all(re.fullmatch('[0-9]{1,9}',s) for s in fields[1:]):
        raise GuardError('unreadable')
    total,used,free,util=map(int,fields[1:])
    if not total or max(used,free)>total or util>100:
        raise GuardError('unreadable')
    rows=apps.strip().splitlines()
    reasons=[]
    # The research preflight requires an empty list. Invalid data always blocks.
    if rows:
        if (all(re.fullmatch('[1-9][0-9]{0,9}',s.strip()) and int(s)<=0xffffffff for s in rows)
                and len({s.strip() for s in rows})==len(rows)):
            reasons.append('apps')
        else:
            reasons.append('appQuery')
    if free<27000:
        reasons.append('free')
    if used>=5500:
        reasons.append('used')
    if util>=20:
        reasons.append('util')
    if ram<11000:
        reasons.append('ram')
    if disk<=15*1024**3:
        reasons.append('disk')
    return dict(at=int(time.time()),reasons=reasons,free=free,used=used,util=util,ram=ram,
                diskMiB=disk//(1<<20),apps=len(rows))


def enforce(snapshot):
    if snapshot['reasons']:
        raise GuardError(snapshot['reasons'][0],snapshot)


def validate_resources(device,apps,ram,disk):
    enforce(assess(device,apps,ram,disk))


def require_cuda():
    require_execution()
    require(os.environ.get('QAGENT_ALLOW_GPU')=='1' and os.environ.get('CUDA_VISIBLE_DEVICES')=='0'
            and os.environ.get('NVIDIA_VISIBLE_DEVICES')=='0','GPU 세션을 별도로 승인하세요.')


def smi(option):
    require_cuda()
    system=Path(os.environ['SystemRoot'])/'System32'
    args=['-q','-x'] if option=='xml' else ['--query-'+option,'--format=csv,noheader,nounits']
    try:
        raw=subprocess.check_output([str(system/'nvidia-smi.exe'),*args],cwd=system,
            stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW,timeout=6)
    except (OSError,subprocess.SubprocessError):
        raise GuardError('appQuery' if option=='compute-apps=pid' else 'smi') from None
    return raw.decode('utf-8','replace').strip()


def read_resources():
    require_cuda()
    memory=(ctypes.c_uint64*8)()
    memory[0]=ctypes.sizeof(memory)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(memory)):
        raise GuardError('system')
    try:
        disk=shutil.disk_usage('.').free
    except OSError:
        raise GuardError('system') from None
    device=smi('gpu=name,memory.total,memory.used,memory.free,utilization.gpu')
    apps=smi('compute-apps=pid')
    return assess(device,apps,memory[2]//(1<<20),disk),apps


def check_windows():
    snapshot,_=read_resources()
    enforce(snapshot)


def desktop_report(snapshot):
    """A valid process count is informational in the Windows extension only."""
    return dict(snapshot,reasons=[r for r in snapshot['reasons'] if r!='apps'])


class Reservation:
    def __init__(self):
        self.proc=None

    def _permission(self):
        require_cuda()

    def check(self):
        self._permission()
        if not self.proc or self.proc.poll() is not None:
            raise GuardError('lost')

    def acquire(self):
        try:
            self._acquire()
        except (OSError,subprocess.SubprocessError):
            raise GuardError('wsl') from None

    def _acquire(self):
        self._permission()
        system=Path(os.environ['SystemRoot'])/'System32'
        engine=Path(__file__).resolve().parents[1]
        self.proc=p=subprocess.Popen([str(system/'wsl.exe'),'--cd',str(engine),'--exec',
            '/usr/bin/python3','-IBS','agent/win_guard.py'],cwd=system,stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        ready=threading.Event()
        response=[]
        def read_lock():
            try:
                response.append(p.stdout.readline(32).strip())
            finally:
                ready.set()
        threading.Thread(target=read_lock,daemon=True).start()
        p.stdin.write(b'lock\n')
        p.stdin.flush()
        if not ready.wait(12) or not response:
            raise GuardError('wsl')
        if response[0]!=b'locked':
            raise GuardError({b'conflict':'lock',b'busy':'other',b'scan':'scan'}.get(response[0],'wsl'))
        self.check()

    def _check_resources(self):
        check_windows()

    def start(self):
        self.acquire()
        self.check()
        self._check_resources()
        self.check()

    def watch(self,child):
        def stop_on_loss():
            self.proc.wait()
            if child.poll() is None:
                child.kill()
        threading.Thread(target=stop_on_loss,daemon=True).start()

    def close(self):
        if self.proc is not None:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=3)
            self.proc.stdout.close()


class DesktopReservation(Reservation):
    """Windows extension launch after the GPU consent dialog. No diagnostic needed."""
    def _check_resources(self):
        snapshot,_=read_resources()
        enforce(desktop_report(snapshot))
