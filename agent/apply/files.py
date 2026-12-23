"""Linux 디렉터리 핸들을 기준으로 한 파일 검사와 조건부 교체."""
from contextlib import contextmanager
import ctypes as C
import fcntl
from hashlib import sha256
import os
import stat
from agent.repository.explorer import DIR_FLAGS,READ_FLAGS,safe_relative

LIB=C.CDLL(None,use_errno=True)
NOREPLACE=1
EXCHANGE=2
EMPTY={'hash':None,'mode':None,'identity':None}


def digest(raw):
    return sha256(raw).hexdigest()


def identity(st):
    return [st.st_dev,st.st_ino]


def filesystem(fd):
    buf=C.create_string_buffer(512)
    if LIB.fstatfs(fd,buf):
        raise OSError('파일시스템 확인 실패')
    return C.c_long.from_buffer(buf).value & 0xffffffff


def rename(fd,old,new,flags):
    if LIB.renameat2(fd,os.fsencode(old),fd,os.fsencode(new),flags):
        error=C.get_errno()
        raise OSError(error,os.strerror(error))


def room(fd,size):
    st=os.fstatvfs(fd)
    if st.f_bavail*st.f_frsize<size*2+1048576 or st.f_favail<32 or st.f_flag & os.ST_RDONLY:
        raise ValueError('여유 공간, 파일 수 또는 쓰기 권한 부족')


def directory(fd,private=False):
    s=os.fstat(fd)
    if (s.st_uid!=os.getuid() or s.st_mode & (0o077 if private else 0o022)
            or s.st_mode & 0o700 != 0o700 or os.listxattr(fd)):
        raise ValueError('소유권·권한 또는 확장 속성이 안전하지 않은 디렉터리')
    return identity(s)


@contextmanager
def walk(path):
    fd=os.open('/',DIR_FLAGS)
    try:
        for part in path.parts[1:]:
            child=os.open(part,DIR_FLAGS,dir_fd=fd)
            os.close(fd)
            fd=child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def lock(root):
    with walk(root) as fd:
        if filesystem(fd)!=0xef53 or not hasattr(LIB,'renameat2'):
            raise ValueError('검증한 Linux ext4 교체 조건이 아닙니다. 9p 및 다른 마운트에서 실파일 변경 차단')
        directory(fd)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('다른 적용 작업이 진행 중입니다.') from None
        yield fd


@contextmanager
def parent(root,rel,expected=None):
    parts=safe_relative(rel).split('/')
    if any(ord(c) in (*range(0x2028,0x202f),*range(0x2066,0x206a)) for c in rel):
        raise ValueError('표시가 모호한 경로')
    if any(p.startswith('.') or len(os.fsencode(p))>255 for p in parts) or not rel.endswith('.py'):
        raise ValueError('숨김 경로 또는 미지원 경로')
    with walk(root) as base:
        fd=os.dup(base)
        try:
            chain=[directory(fd)]
            for part in parts[:-1]:
                child=os.open(part,DIR_FLAGS,dir_fd=fd)
                os.close(fd)
                fd=child
                chain.append(directory(fd))
                if chain[-1][0]!=chain[0][0]:
                    raise ValueError('다른 마운트 경계')
            if expected and chain!=expected:
                raise ValueError('상위 디렉터리 변경 · '+rel)
            yield fd,parts[-1],chain
        finally:
            os.close(fd)


def generation(handle):
    """Linux statx의 생성 시각은 이름 교환 후에도 유지된다. inode 재사용도 구분한다."""
    import struct
    buf=C.create_string_buffer(256)
    if not hasattr(LIB,'statx') or LIB.statx(handle,b'',0x1000,0x800,buf) or not C.c_uint.from_buffer(buf).value & 0x800:
        raise ValueError('객체 생성 시각을 검증할 수 없습니다.')
    sec,nsec=struct.unpack_from('=qI',buf,80)
    return dict(birth=sec*10**9+nsec,mtime=os.fstat(handle).st_mtime_ns)


def read(fd,name,limit,private=False,versioned=False):
    try:
        first=os.stat(name,dir_fd=fd,follow_symlinks=False)
    except FileNotFoundError:
        return EMPTY.copy(),None
    if (not stat.S_ISREG(first.st_mode) or first.st_nlink!=1 or first.st_uid!=os.getuid()
            or first.st_size>limit or first.st_mode & (0o7077 if private else 0o7022)
            or first.st_mode & 0o600!=0o600):
        raise ValueError('파일 유형·소유권·모드·링크 또는 크기 제한 · '+name)
    with os.fdopen(os.open(name,READ_FLAGS,dir_fd=fd),'rb') as f:
        s=os.fstat(f.fileno())
        if identity(s)!=identity(first) or os.listxattr(f.fileno()):
            raise ValueError('파일 교체 또는 확장 속성 감지')
        data=f.read(limit+1)
        extra=generation(f.fileno()) if versioned else {}
        last=os.fstat(f.fileno())
        if len(data)!=first.st_size or first.st_ctime_ns!=last.st_ctime_ns:
            raise ValueError('읽는 중 변경 감지')
        return dict(hash=digest(data),identity=identity(s),mode=stat.S_IMODE(s.st_mode),gid=s.st_gid,**extra),data


def write_data(handle,raw):
    remaining=memoryview(raw)
    while remaining:
        n=os.write(handle,remaining[:65536])
        if not n:
            raise OSError('파일 기록 중단')
        remaining=remaining[n:]


def create(fd,name,raw,mode=0o600,gid=None,record=None):
    # 이름 공개 전에 중단되면 마지막 FD가 닫힐 때 커널이 회수한다.
    handle=os.open('.',os.O_RDWR|os.O_TMPFILE,0o600,dir_fd=fd)
    try:
        who=identity(os.fstat(handle))
        if gid is not None and os.fstat(handle).st_gid!=gid:
            os.fchown(handle,-1,gid)
        write_data(handle,raw)
        os.fchmod(handle,mode)
        os.fsync(handle)
        if record:
            record(who,generation(handle))
        os.link('/proc/self/fd/'+str(handle),name,dst_dir_fd=fd,follow_symlinks=True)
        if record:
            # 링크된 객체를 재확인하고 연결 수 변경까지 동기화한다.
            linked=os.open(name,READ_FLAGS,dir_fd=fd)
            try:
                if identity(os.fstat(linked))!=who:
                    raise ValueError('준비 파일 교체 감지')
                os.fsync(linked)
            finally:
                os.close(linked)
        os.fsync(fd)
        return who
    finally:
        os.close(handle)
