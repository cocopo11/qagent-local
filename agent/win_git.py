"""Read local Git object snapshots. Never run Git in the user's working tree."""
from contextlib import ExitStack
from pathlib import Path
import os
import subprocess
import tempfile
import threading

from agent.repository.explorer import text_reason, source_candidate
from agent.repository.git import GitSnapshot, OID
from agent.repository.index import git_oid
from agent.why import require
from agent.windows import MAX_FILE, pinned, plain, read_regular, relative


def executable():
    if os.name!='nt':  # The offline Linux builder runs the same plumbing tests.
        return Path('/usr/bin/git')
    base=Path(os.environ['ProgramFiles'])
    require(base.is_absolute() and base.name.casefold()=='program files', 'Git 설치 경로를 확인하세요.')
    exe=base/'Git/mingw64/bin/git.exe'
    require(exe.resolve()==exe and exe.is_file(), 'Program Files에 Git for Windows x64를 설치하세요.')
    return exe


def head_id(meta):
    def read(name,limit):
        path=meta/relative(name)
        with ExitStack() as stack:
            for parent in reversed(path.parents):
                if meta in parent.parents:stack.enter_context(pinned(parent,True))
            data=read_regular(path,limit)
            require(len(data)<=limit,'Git 참조 크기 초과')
            return data
    head=read('HEAD',4096).strip()
    if head.startswith(b'ref: refs/heads/'):
        ref=head[5:].decode()
        try:
            head=read(ref,512).strip()
        except FileNotFoundError:
            try:
                lines=read('packed-refs',8*1024**2).splitlines()
            except FileNotFoundError:
                lines=[]
            head=next((v.split(b' ',1)[0] for v in lines if v.endswith(b' '+ref.encode())),None)
    require(head is None or OID.fullmatch(head),'표준 SHA-1 Git 저장소만 지원합니다.')
    return head


def check_objects(objects,check):
    # Reject indirections before pointing a clean, temporary Git directory at these objects.
    count=0
    def walk(folder,depth):
        nonlocal count
        require(depth<=3,'지원하지 않는 Git 객체 구조입니다.')
        with pinned(folder,True),os.scandir(folder) as listing:
            for entry in listing:
                count+=1
                if count%128==0:check()
                require(count<=60000 and entry.name.casefold().rstrip(' .') not in ('alternates','http-alternates'),
                        '외부 객체 또는 대규모 저장소는 지원하지 않습니다.')
                path=folder/entry.name
                if entry.is_dir(follow_symlinks=False):
                    walk(path,depth+1)
                else:
                    plain(path,False)
    walk(objects,0)


class Reader(GitSnapshot):
    """Share the existing HEAD/index parsers, with fixed binaries and Windows-safe reads."""
    def __init__(self,root,scratch,check):
        self.folder,self.check,self.exe=scratch,check,executable()
        require(root not in self.exe.parents and root not in scratch.parents,'프로젝트 밖의 Git과 임시 폴더가 필요합니다.')
        meta=root/'.git'
        objects=meta/'objects'
        check_objects(objects,check)
        self.commit=head_id(meta)
        (scratch/'refs').mkdir()
        (scratch/'objects').mkdir()
        (scratch/'HEAD').write_bytes((self.commit or b'ref: refs/heads/unborn')+b'\n')
        try:
            index=read_regular(meta/'index',16*1024**2)
        except FileNotFoundError:
            raise ValueError('Git 인덱스가 없습니다. 먼저 파일을 스테이징하세요.') from None
        require(len(index)<=16*1024**2,'Git 인덱스가 너무 큽니다.')
        (scratch/'index').write_bytes(index)
        self.env=dict(PATH=str(self.exe.parent),HOME=str(scratch),TEMP=str(scratch),TMP=str(scratch),
                      GIT_OBJECT_DIRECTORY=str(objects),GIT_CONFIG_NOSYSTEM='1',GIT_ATTR_NOSYSTEM='1',
                      GIT_CONFIG_GLOBAL=str(scratch/'empty'),GIT_OPTIONAL_LOCKS='0',GIT_ALLOW_PROTOCOL='',
                      GIT_TERMINAL_PROMPT='0',GIT_NO_LAZY_FETCH='1',LC_ALL='C.UTF-8')
        if os.name=='nt':
            self.env.update(SystemRoot=os.environ['SystemRoot'],WINDIR=os.environ['SystemRoot'])
        self.unsupported=False

    def run(self,*args):
        self.check()
        require(args[0] in ('ls-tree','ls-files','cat-file'),'지원하지 않는 Git 조회입니다.')
        command=[str(self.exe),'--no-pager','--no-replace-objects','--literal-pathspecs',
                 '--git-dir='+str(self.folder),'-c','core.hooksPath='+str(self.folder/'no-hooks'),
                 '-c','core.fsmonitor=false','-c','gc.auto=0',*args]
        limit=MAX_FILE if args[0]=='cat-file' else 4*1024**2
        with subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              cwd=self.folder,env=self.env,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as child:
            timer=threading.Timer(6,child.kill)
            timer.start()
            try:
                raw=child.stdout.read(limit+1)
                require(len(raw)<=limit,'Git 출력 한도 초과')
                require(child.wait()==0,'Git 객체나 인덱스를 안전하게 읽을 수 없습니다.')
            finally:
                timer.cancel()
                if child.poll() is None:child.kill()
        return raw

    def text(self,entry,path):
        if not entry:return ''
        oid=entry[1]
        require(OID.fullmatch(oid.encode()) and int(self.run('cat-file','-s',oid))<=MAX_FILE,
                'Git 원본 크기 또는 형식을 확인하세요.')
        raw=self.run('cat-file','blob',oid)
        body,reason=text_reason(raw)
        require(not reason and source_candidate(path,body) and git_oid(raw)==oid,'보호된 Git 원문은 비교할 수 없습니다.')
        return body


def snapshot(root,bodies,area,selected,check):
    """Only Python paths admitted by the current Windows index may be inspected."""
    require(area in ('staged','unstaged'),'Git 영역을 선택하세요.')
    root=Path(root)
    try:
        with ExitStack() as stack:
            for directory in (*reversed(root.parents),root,root/'.git',root/'.git/objects'):
                if directory!=Path(root.anchor):stack.enter_context(pinned(directory,True))
            scratch=Path(stack.enter_context(tempfile.TemporaryDirectory()))
            git=Reader(root,scratch,check)
            index=git.entries(True)
            base=git.entries(False) if area=='staged' else {}
            available={}
            for path in sorted(bodies):
                before,after=base.get(path),index.get(path)
                if area=='staged':
                    if not after or before and before[1]==after[1]:continue
                    available[path]=(before,after)
                elif after and after[1] not in {git_oid(v.encode()) for v in (bodies[path],bodies[path].replace('\r\n','\n'))}:
                    available[path]=(after,None)
            pairs={}
            for path in selected:
                require(path in available,'선택한 Git 변경이 없어졌습니다. 목록을 새로 여세요.')
                a,b=available[path]
                left=git.text(a,path)
                right=git.text(b,path) if b else bodies[path]
                require(left.replace('\r\n','\n')!=right.replace('\r\n','\n'),'줄바꿈 또는 파일 속성만 달라졌습니다.')
                pairs[path]=(left,right)
            return available,pairs
    except (OSError,subprocess.SubprocessError,UnicodeError):
        raise ValueError('프로젝트 루트의 일반 .git 폴더, Git 설치 및 읽기 권한을 확인하세요.') from None
