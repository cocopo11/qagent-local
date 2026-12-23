"""시스템 Python -IBS 전용 진입점. 모든 격리 검사가 끝나기 전에는 대상 모듈을 읽어들이지 않는다."""
import asyncio
import ctypes as C
import errno
import importlib
import json
import os
import pathlib
import re
import resource
import signal
import socket
import stat
import sys
import time
import unittest

lib=C.CDLL(None,use_errno=True)
sec=C.CDLL('/lib/x86_64-linux-gnu/libseccomp.so.2')
Path=pathlib.Path
LIMITS={resource.RLIMIT_AS:384<<20,resource.RLIMIT_CPU:4,resource.RLIMIT_CORE:0,
        resource.RLIMIT_FSIZE:4<<20,resource.RLIMIT_NPROC:0,resource.RLIMIT_NOFILE:48}
PACKAGES=('pytest','_pytest','pluggy','iniconfig','packaging','py','py.py','pygments','colorama','exceptiongroup')
PROOF=b'QA7-READY\n'


def ensure(ok,reason):
    if not ok:
        raise RuntimeError(reason)


def mount(src,path,kind,flags,options=None):
    result=lib.mount(src,os.fsencode(path),kind,C.c_ulong(flags),options)
    ensure(result==0,'mount '+path+' '+str(C.get_errno()))


def readonly(src,dest):
    path=Path(dest)
    if Path(src).is_dir():
        path.mkdir()
    else:
        path.touch()
    mount(os.fsencode(src),dest,None,4096)
    mount(None,dest,None,4096|32|7)
    ensure(os.statvfs(dest).f_flag & os.ST_RDONLY,'readonly')


def drop(last):
    ensure(lib.prctl(38,1,0,0,0)==0,'no_new_privs')
    for i in range(last+1):
        ensure(lib.prctl(24,i,0,0,0)==0,'bounding')
    header=(C.c_uint32*2)(0x20080522,0)
    ensure(lib.capset(header,(C.c_uint32*6)())==0,'capset')


def filter_calls():
    # 기본 거부. 실행, 프로세스 생성, 장치 제어, 네트워크, 네임스페이스 변경은 허용하지 않는다.
    sec.seccomp_init.restype=C.c_void_p
    ctx=C.c_void_p(sec.seccomp_init(0x50000|errno.EPERM))
    ensure(ctx,'seccomp')
    names="""read write close statfs fstatfs fstat newfstatat stat lstat statx lseek pread64 readv writev
    openat access faccessat getdents64 readlink readlinkat getcwd chdir
    dup dup2 dup3 fcntl mkdir mkdirat unlink unlinkat rmdir rename renameat renameat2
    ftruncate fsync fdatasync umask mmap mprotect munmap mremap madvise brk
    futex clock_gettime clock_nanosleep nanosleep gettimeofday time getrusage
    getpid getppid gettid getuid geteuid getgid getegid getrandom uname sysinfo
    rt_sigaction rt_sigprocmask rt_sigreturn sigaltstack exit exit_group
    poll ppoll select pselect6 epoll_create1 epoll_ctl epoll_wait epoll_pwait
    socketpair recvfrom sendto getsockname getpeername getsockopt setsockopt shutdown
    capget sched_yield sched_getaffinity"""
    for name in names.split():
        number=sec.seccomp_syscall_resolve_name(name.encode())
        ensure(number>=0 and sec.seccomp_rule_add(ctx,0x7fff0000,number,0)==0,'rule')
    # asyncio의 로컬 소켓 쌍에 필요한 FIONBIO만 허용한다.
    class Comparison(C.Structure):
        _fields_=[('arg',C.c_uint),('op',C.c_int),('a',C.c_uint64),('b',C.c_uint64)]
    ioctl=sec.seccomp_syscall_resolve_name(b'ioctl')
    ensure(sec.seccomp_rule_add_array(ctx,0x7fff0000,ioctl,1,C.byref(Comparison(1,4,0x5421,0)))==0,'ioctl')
    # 자기 프로세스에 대한 제한 조회만 허용한다. 새 제한 포인터는 NULL이어야 한다.
    query=(Comparison*2)(Comparison(0,4,0,0),Comparison(2,4,0,0))
    call=sec.seccomp_syscall_resolve_name(b'prlimit64')
    ensure(sec.seccomp_rule_add_array(ctx,0x7fff0000,call,2,query)==0,'prlimit64')
    ensure(sec.seccomp_load(ctx)==0,'filter')
    sec.seccomp_release(ctx)


def trusted_runtime():
    import sysconfig
    minor=sys.version_info[:2]
    ensure(minor in {(3,12),(3,13)},'unsupported Python')
    version='python%d.%d'%minor
    exe=Path(sys.executable).resolve(strict=True)
    runtime=Path(sysconfig.get_path('stdlib'))
    ensure(exe==Path('/usr/bin')/version and runtime==Path('/usr/lib')/version
           and runtime.resolve(strict=True)==runtime and (runtime/'os.py').is_file(),'runtime mismatch')
    for target in (exe,runtime):
        for path in (target,*target.parents):
            st=path.stat()
            ensure(not st.st_mode&0o022,'untrusted runtime')
    return str(runtime)


def setup(data):
    runtime=trusted_runtime()
    ensure(os.getpid()==1 and os.getuid()==os.geteuid()==os.getgid()==65534,'uid')
    for name,prior in data['namespaces'].items():
        ensure(os.readlink('/proc/self/ns/'+name)!=prior,'namespace '+name)
    ensure(set(x.split(':')[0].strip() for x in Path('/proc/net/dev').read_text().splitlines()[2:])=={'lo'},'net')
    ensure(not any(int(x)>3 for x in os.listdir('/proc/self/fd')),'descriptors')
    for fd in (0,1,2):
        ensure(stat.S_ISFIFO(os.fstat(fd).st_mode),'pipe')
    mount(None,'/',None,16384|262144)
    mount(b'tmpfs','/tmp',b'tmpfs',14,b'size=24m,nr_inodes=4096,mode=755')
    readonly(runtime,'/tmp/runtime')
    Path('/tmp/pkg').mkdir()
    for name in PACKAGES:
        src=Path('/usr/lib/python3/dist-packages')/name
        if src.exists() and not src.is_symlink():
            readonly(str(src),'/tmp/pkg/'+name)
    Path('/tmp/tmp').mkdir()
    mount(b'tmpfs','/tmp/tmp',b'tmpfs',14,b'size=8m,nr_inodes=512,mode=700')
    Path("/tmp/tmp/empty.ini").touch()
    Path('/tmp/work').mkdir()
    for p,text in data['files'].items():
        ensure(not p.startswith('/') and not any(x in ('','.','..') for x in p.split('/')),'relative')
        dest=Path('/tmp/work')/p
        dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as f:
            f.write(text.encode())
    mount(None,'/tmp',None,32|15)
    ensure(os.statvfs('/tmp/work').f_flag & os.ST_RDONLY,'source mount')
    socket.sethostname(b'qagent')
    os.chdir('/tmp')
    # 경계 진입 전 필요한 정보를 얻고 chroot 이후 모든 권한을 없앤다.
    last=int(Path('/proc/sys/kernel/cap_last_cap').read_text())
    os.chroot('.')
    os.chdir('/work')
    drop(last)
    os.environ.clear()
    os.environ.update(QAGENT_DISABLE_MODEL_EXECUTION='1',QAGENT_ALLOW_MODEL_EXECUTION='0',QAGENT_CPU_ONLY='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',OMP_NUM_THREADS='1',MKL_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1',CUDA_VISIBLE_DEVICES='',NVIDIA_VISIBLE_DEVICES='void',HOME='/tmp',TMPDIR='/tmp',PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',PYTHONDONTWRITEBYTECODE='1')
    sys.path[:]=['/runtime','/runtime/lib-dynload','/pkg','/work','/work/src']
    sys.path_importer_cache.clear()
    sys.argv=['qagent-test']
    for key,value in LIMITS.items():
        if key==resource.RLIMIT_NPROC: continue
        resource.setrlimit(key,(value,value))
        ensure(resource.getrlimit(key)==(value,value),'rlimit')
    ensure(lib.prctl(39,0,0,0,0)==1,'no_new_privs')
    for i in range(last+1):
        ensure(lib.prctl(23,i,0,0,0)==0,'bounding')


def verify():
    resource.setrlimit(resource.RLIMIT_NPROC,(0,0))
    ensure(resource.getrlimit(resource.RLIMIT_NPROC)==(0,0),"nproc")
    filter_calls()
    header=(C.c_uint32*2)(0x20080522,0)
    caps=(C.c_uint32*6)()
    ensure(lib.capget(header,caps)==0 and not any(caps),'capget')
    ensure(set(os.listdir('/'))=={'runtime','tmp','work','pkg'},'root')
    ensure(os.statvfs('/tmp').f_blocks*os.statvfs('/tmp').f_frsize<=8<<20,'tmpfs')
    for fn in (lambda:socket.socket(),lambda:open('/work/.write','xb'),lambda:lib.unshare(0)):
        try:
            val=fn()
        except OSError as e:
            ensure(e.errno in (errno.EPERM,errno.EROFS),'probe')
        else:
            ensure(val==-1 and C.get_errno()==errno.EPERM,'denial')
    os.write(2,PROOF)


def failure(exc):
    name=type(exc).__name__
    if name not in ('AssertionError','TypeError','IndexError','KeyError','ValueError','RuntimeError',
                    'ZeroDivisionError','ImportError','ModuleNotFoundError','NameError','AttributeError',
                    'MemoryError','SyntaxError','IndentationError','PermissionError','FileNotFoundError',
                    'OverflowError','RecursionError','TimeoutError','OSError','StopIteration'):
        name='Exception'
    frames=[]
    tb=exc.__traceback__
    while tb:
        path=tb.tb_frame.f_code.co_filename
        if path.startswith('/work/'):
            frames.append([path[6:],tb.tb_lineno])
        tb=tb.tb_next
    message=''
    if name=='AssertionError' and re.fullmatch(r'[-0-9. TrueFalsNon]+ (?:!=|==|is not|not less than) [-0-9. TrueFalsNon]+',str(exc)[:120]):
        message=str(exc)[:120]
    return [name,frames[-4:],message]


class Results(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.rows=[]

    def record(self,test,status,error=None):
        self.rows.append([test.id(),status,failure(error[1]) if error else None])

    def addSuccess(self,t): self.record(t,'pass')
    def addError(self,t,e): self.record(t,'error',e)
    def addFailure(self,t,e): self.record(t,'fail',e)
    def addSkip(self,t,reason): self.record(t,'skip')
    def addExpectedFailure(self,t,e): self.record(t,'skip')
    def addUnexpectedSuccess(self,t): self.record(t,'error')
    def addSubTest(self,t,sub,e):
        if e and not any(row[0]==t.id() for row in self.rows):
            self.record(t,'fail',e)


def run_tests(data):
    result=Results()
    if data['runner']=='probe':
        return [],'ready'
    if data['runner']=='pytest':
        # 3자 자동 플러그인과 프로젝트 설정을 사용하지 않는다.
        import pytest
        class Plugin:
            def pytest_runtest_logreport(self,report):
                if report.failed or report.skipped or report.when=='call':
                    outcome='skip' if report.skipped else 'fail' if report.failed else 'pass'
                    result.rows.append([report.nodeid,outcome,['AssertionError',[[report.location[0],report.location[1]+1]],''] if report.failed else None])
        rc=pytest.main(['-c','/tmp/empty.ini','--noconftest','-p','no:cacheprovider','--rootdir=/work','-q','--',*data['tests']],plugins=[Plugin()])
        return result.rows,'done' if rc in (0,1,5) else 'collection'
    suite=unittest.TestSuite()
    for p in data['tests']:
        module=importlib.import_module(p[:-3].replace('/','.'))
        ensure(Path(module.__file__)==Path('/work')/p,'module')
        suite.addTests(unittest.TestLoader().loadTestsFromModule(module))
    suite.run(result)
    return result.rows,'done'


def main():
    data=json.loads(sys.stdin.buffer.read())
    setup(data)
    pid=os.fork()
    if pid:
        # 단말 프로세스가 죽어도 PID 1이 벽시계 제한을 강제한다.
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            done,status=os.waitpid(pid,os.WNOHANG)
            if done:
                os._exit(128+os.WTERMSIG(status) if os.WIFSIGNALED(status) else os.WEXITSTATUS(status))
            time.sleep(.01)
        os.kill(pid,signal.SIGKILL)
        os.waitpid(pid,0)
        os._exit(124)
    verify()
    channel=os.dup(2)
    os.dup2(1,2)
    try:
        rows,status=run_tests(data)
        problem=None
    except BaseException as e:
        rows,status,problem=[],'collection',failure(e)
    rss=resource.getrusage(resource.RUSAGE_SELF)
    output=json.dumps([rows,status,problem,rss.ru_maxrss,rss.ru_utime+rss.ru_stime],ensure_ascii=True).encode()
    os.write(channel,output)
    os._exit(0)


if __name__=='__main__':
    try:
        main()
    except BaseException as e:
        # 대상에서 나온 문자열은 진단 채널로 전달하지 않는다.
        os.write(2,('blocked '+type(e).__name__+' '+str(e)[:60]).encode('utf8','replace'))
        os._exit(125)
