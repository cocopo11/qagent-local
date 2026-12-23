"""Native per-user Windows store. No model execution, project configuration or device probes."""
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time
from urllib.parse import urlsplit
from zipfile import ZipFile, BadZipFile

if __name__ == '__main__':
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        raise SystemExit(2)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import pinned as hub
from agent.execution import require_execution
from agent.windows import pinned, plain, relative
from agent.why import require
from agent.win_catalog import ARCHIVES, BASE, MIB, PARTS, SERVER, expected, packages

STORE = 'qwen4-ud-q4-xl-b13435'
BLOCK = 4*MIB
CHANGED = '설치 상태가 달라졌습니다. 모델 관리를 다시 여세요.'
DAMAGED = 'SHA-256 불일치 · 중간본 또는 손상된 관리 항목을 확인한 뒤 삭제하고 다시 설치하세요.'
BUSY = '다른 창에서 관리 모델을 사용하고 있습니다. 해당 세션을 먼저 종료하세요.'
LIMIT = 1024*MIB
OWNER = b'QAgent Local managed store v1\n'


def local_root(folder):
    base = Path(os.environ.get('LOCALAPPDATA', ''))
    workspace = Path(folder)
    require(sys.platform == 'win32' and sys.maxsize > 2**32, 'Windows x64 로컬 전용입니다.')
    import ctypes
    require(base.is_absolute() and re.fullmatch('[a-zA-Z]:', base.drive)
            and ctypes.windll.kernel32.GetDriveTypeW(base.anchor) == 3 and base.resolve(strict=True) == base,
            '로컬 고정 드라이브의 사용자 앱 데이터 폴더를 확인하세요.')
    relative(base.relative_to(base.anchor).as_posix())
    require(workspace.is_absolute() and re.fullmatch('[a-zA-Z]:', workspace.drive)
            and workspace.resolve(strict=True) == workspace, '로컬 프로젝트 폴더를 확인하세요.')
    check_location(base, workspace)
    return base


def check_location(base, workspace):
    owner = base/'QAgentLocal'
    require(not owner.is_relative_to(workspace) and not workspace.is_relative_to(owner),
            '관리 저장소와 프로젝트 폴더를 분리하세요.')


@contextmanager
def exclusive(lock, initialize):
    if initialize and not os.path.lexists(lock) and not any(lock.parent.iterdir()):
        with lock.open('xb') as marker:
            marker.write(OWNER)
    require(os.path.lexists(lock), 'QAgent가 만든 관리 폴더인지 확인할 수 없습니다.')
    with pinned(lock, False), lock.open('r+b') as fd:
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(fd.fileno(), msvcrt.LK_NBLCK, 1)
            else:  # portable filesystem tests
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError(BUSY) from None
        require(fd.read(len(OWNER)+1) == OWNER, '관리 폴더의 소유 표시가 다릅니다.')
        yield  # closing the descriptor also releases a crashed session's lock


def inventory(store, profile):
    files = {}
    for label, allowed in (('model', PARTS), (profile, expected(profile))):
        authorized = set(allowed) | {name+'.part' for name in allowed}
        for path in (store/label).iterdir():
            require(path.name in authorized, '관리 폴더에 알 수 없는 파일이 있습니다. 다른 파일을 옮겨 주세요.')
            st = plain(path, False)
            files[label+'/'+path.name] = [st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev]
    return files


@contextmanager
def locked(base, profile, create=False):
    packages(profile)
    store = base/'QAgentLocal'/STORE
    with ExitStack() as stack:
        for parent in (*reversed(base.parents), base):
            if parent != Path(base.anchor):
                stack.enter_context(pinned(parent, True))
        for directory in (store.parent, store):
            if create:
                directory.mkdir(exist_ok=True)
            if not os.path.lexists(directory):
                yield store, {}
                return
            stack.enter_context(pinned(directory, True))
        stack.enter_context(exclusive(store/'.lock', create))
        for label in ('model', 'cpu', 'cuda'):
            directory = store/label
            directory.mkdir(exist_ok=True)
            stack.enter_context(pinned(directory, True))
        yield store, inventory(store, profile)


def plan(base, store, files, profile):
    size = lambda name: files.get(name, [0])[0]
    done = all(size('model/'+name) == f['size'] for name, f in PARTS.items())
    parts = sum(size('model/'+name+'.part') for name in PARTS)
    remaining = sum(max(0, f['size']-size('model/'+name+'.part')) for name, f in PARTS.items()
                    if 'model/'+name not in files)
    missing = [k for k, group in packages(profile).items()
               if any(profile+'/'+name not in files for name in group)]
    transfer = remaining + sum(ARCHIVES[k][1] for k in missing)
    # Bound extracted binaries and temp ZIP space separately from model bytes.
    required = transfer + len(missing)*LIMIT + (256*MIB if transfer else 0)
    state = [str(store), profile, files]
    return dict(profile=profile, location=str(store), model=hub.MODEL, revision=hub.REV,
                repo=hub.REPO, license=hub.MODEL_DOC['license'], runtime=[ARCHIVES[k][0] for k in missing],
                stamp=sha256(json.dumps(state, sort_keys=True).encode()).hexdigest(),
                modelBytes=sum(f['size'] for f in PARTS.values()), partBytes=parts,
                ready=done and not missing and not any(k.endswith('.part') for k in files),
                modelReady=done, runtimeReady=not missing, transfer=transfer,
                required=required, free=shutil.disk_usage(base).free,
                modelStored=sum(v[0] for k,v in files.items() if k.startswith('model/')),
                runtimeStored=sum(v[0] for k,v in files.items() if k.startswith(profile+'/')),
                hasModel=any(k.startswith('model/') for k in files),
                hasRuntime=any(k.startswith(profile+'/') for k in files),
                hasPartial=any(k.endswith('.part') for k in files))


def transport(key):
    require_execution()
    name, limit, _ = ARCHIVES[key]
    target = BASE+name
    for _ in range(3):
        url = urlsplit(target)
        require(url.scheme == 'https' and url.netloc in ('github.com', 'release-assets.githubusercontent.com'),
                'GitHub 공식 배포 경로만 허용됩니다.')
        conn = http.client.HTTPSConnection(url.hostname, timeout=30)
        try:
            conn.request('GET', url.path+('?'+url.query if url.query else ''),
                         headers={'Accept-Encoding':'identity', 'User-Agent':'QAgent-Local'})
            r = conn.getresponse()
            if r.status in (301,302,303,307,308):
                target = r.getheader('Location','')
                continue
            raw = r.getheader('Content-Length','')
            require(r.status == 200 and re.fullmatch('[0-9]{1,10}', raw) and 0 < int(raw) <= limit
                    and r.getheader('Content-Encoding','identity') == 'identity', '실행 환경 전송 크기 또는 응답 오류')
            while data := r.read(BLOCK):
                yield int(raw), data
            return
        except (OSError, http.client.HTTPException):
            raise ValueError('GitHub 전송이 중단되었습니다. 설치를 다시 선택하세요.') from None
        finally:
            conn.close()
    raise ValueError('배포 경로 변경 한도 초과')


def read_hash(stream, label, total, progress):
    h = sha256()
    progress(label, 0, total)
    while buf := stream.read(BLOCK):
        h.update(buf)
        progress(label, stream.tell(), total)
    return h


def verify_file(path, digest, progress, size=None):
    with pinned(path, False, readonly=True), path.open('rb') as stream:
        length = os.fstat(stream.fileno()).st_size
        error = path.name+' · '+DAMAGED
        require(length == size if size is not None else 0 < length <= LIMIT, error)
        require(read_hash(stream, 'SHA-256 · '+path.name, length, progress).hexdigest() == digest, error)


def promote(part, dest):
    require(not os.path.lexists(dest), CHANGED)
    plain(part, False)
    part.rename(dest)  # Windows refuses an existing destination.


def model_file(dest, item, progress, download):
    partial = dest.with_name(dest.name+'.part')
    size = item['size']
    with ExitStack() as stack:
        if os.path.lexists(partial):
            stack.enter_context(pinned(partial, False))
            out = stack.enter_context(partial.open('r+b'))
        else:
            out = stack.enter_context(partial.open('xb+'))
        offset = os.fstat(out.fileno()).st_size
        require(offset <= size, DAMAGED)
        h = read_hash(out, '중간본 확인 · '+dest.name, offset, progress)
        require(out.tell() == offset, CHANGED)
        if offset < size:
            revision, start, length, blocks = download(item, offset)
            require((revision, start, length) == (hub.REV, offset, size), '모델 이어받기 응답 오류')
            for data in blocks:
                require(0 < len(data) <= BLOCK and out.tell()+len(data) <= size, '모델 크기 초과')
                out.write(data)
                h.update(data)
                progress('GGUF · '+dest.name, out.tell(), size)
        require(out.tell() == size, '모델 전송 중단 · 설치를 다시 선택하면 이어받습니다.')
        require(h.hexdigest() == item['sha256'], dest.name+' · SHA-256 불일치 · 중간본 정리 후 다시 설치하세요.')
        out.flush()
        os.fsync(out.fileno())
    promote(partial, dest)


def unpack(archive, dest, group, pins, need, progress):
    with ZipFile(archive) as z:
        rows = z.infolist()
        require(len(rows) <= 256 and sum(i.file_size for i in rows) <= LIMIT, '실행 환경 압축 크기 오류')
        found = {}
        seen = set()
        for row in rows:
            name = row.filename
            require(row.orig_filename == name and re.fullmatch(r'[A-Za-z0-9_.+ -]+', name)
                    and name not in ('.','..') and name.casefold() not in seen
                    and stat.S_IFMT(row.external_attr >> 16) in (0, stat.S_IFREG),
                    '실행 환경 압축 경로 또는 유형 오류')
            seen.add(name.casefold())
            if name in group:
                found[name] = row
        require(found.keys() == group, '실행 환경 구성 파일 누락')
        for name in sorted(need):
            row = found[name]
            part = dest/(name+'.part')
            h = sha256()
            with z.open(row) as source, part.open('xb') as out:
                while buf := source.read(BLOCK):
                    out.write(buf)
                    h.update(buf)
                    progress('실행 환경 · '+name, out.tell(), row.file_size)
                require(out.tell() == row.file_size and h.hexdigest() == pins[name], name+' · '+DAMAGED)
            promote(part, dest/name)


def runtime_files(dest, profile, files, progress, fetch):
    pins = expected(profile)
    for key, group in packages(profile).items():
        need = {n for n in group if profile+'/'+n not in files}
        if not need:
            continue
        name, limit, digest = ARCHIVES[key]
        with tempfile.TemporaryFile(dir=dest.parent) as archive:
            h = sha256()
            length = None
            for total, buf in fetch(key):
                require(0 < total <= limit and length in (None,total) and
                        0 < len(buf) <= BLOCK and archive.tell()+len(buf) <= total, '실행 환경 전송 한도 초과')
                length = total
                archive.write(buf)
                h.update(buf)
                progress('GitHub · '+name, archive.tell(), total)
            require(archive.tell() == length and h.hexdigest() == digest, DAMAGED)
            archive.seek(0)
            unpack(archive, dest, group, pins, need, progress)


def delete_selected(store, files, profile, operation):
    for key in sorted(files):
        if operation == 'reset' and not key.endswith('.part'):
            continue
        if operation == 'removeModel' and not key.startswith('model/'):
            continue
        if operation == 'removeRuntime' and not key.startswith(profile+'/'):
            continue
        path = store/key
        st = plain(path, False)
        require([st.st_size, st.st_mtime_ns, st.st_ino, st.st_dev] == files[key], CHANGED)
        path.unlink()


def manage(base, profile, operation, stamp, progress, *, fetch=transport, download=hub.download):
    require(operation in ('status','verify','install','reset','removeRuntime','removeModel'), '관리 작업 오류')
    with locked(base, profile, operation == 'install') as (store, files):
        state = plan(base, store, files, profile)
        if operation == 'status':
            return state
        require(stamp == state['stamp'] and store.is_dir(), CHANGED)
        if operation in ('reset','removeModel','removeRuntime'):
            delete_selected(store, files, profile, operation)
        else:
            installing = operation == 'install'
            require(installing or state['ready'], '설치가 완료되지 않았습니다.')
            require(not installing or state['free'] >= state['required'], '설치 여유 공간이 부족합니다.')
            for name, digest in expected(profile).items():
                if profile+'/'+name in files:
                    verify_file(store/profile/name, digest, progress)
            for name, item in PARTS.items():
                if 'model/'+name in files:
                    verify_file(store/'model'/name, item['sha256'], progress, item['size'])
            if installing:
                require(not any(k.endswith('.part') and (k.startswith(profile+'/') or k[:-5] in files)
                                for k in files), '중간본 정리 후 설치를 다시 선택하세요.')
                runtime_files(store/profile, profile, files, progress, fetch)
                for name, item in PARTS.items():
                    if 'model/'+name not in files:
                        model_file(store/'model'/name, item, progress, download)
        result = plan(base, store, inventory(store, profile), profile)
        if operation in ('install','verify'):
            require(result['ready'], CHANGED)
        return result


def session_files(stack, config, profile):
    """Keep the store lock until the approved session ends. Hash under win_model's file locks."""
    require(set(config) == {'folder','profile','managed','stamp'} and config['managed'] is True, CHANGED)
    base = local_root(config['folder'])
    store, files = stack.enter_context(locked(base, profile))
    state = plan(base, store, files, profile)
    require(state['ready'] and config['stamp'] == state['stamp'], CHANGED)
    pins = {str(store/profile/name):digest for name,digest in expected(profile).items()}
    pins.update({str(store/'model'/name):item['sha256'] for name,item in PARTS.items()})
    return store/profile/SERVER, store/'model'/next(iter(PARTS)), pins


def progress_sender():
    last, previous = 0, ''
    def send(label, done, total):
        nonlocal last, previous
        now = time.monotonic()
        if label != previous or now-last >= 0.5 or done == total:
            print(json.dumps(dict(progress=label, done=done, total=total)), flush=True)
            last, previous = now, label
    return send


def main():
    require_execution()
    raw = sys.stdin.buffer.readline(32769)
    require(len(raw) <= 32768 and raw.endswith(b'\n'), '관리 요청 길이 오류')
    data = json.loads(raw)
    require(set(data) == {'folder','profile','operation','stamp'} and
            os.getenv('QAGENT_STORE_ACTION') == data['operation'] and
            os.getenv('QAGENT_ALLOW_GPU') == '0', '관리 작업 승인이 필요합니다.')
    if data['operation'] == 'install':
        require(os.getenv('HF_HUB_OFFLINE') == '0' and os.getenv('TRANSFORMERS_OFFLINE','0') == '0',
                '오프라인 환경에서 설치가 차단됩니다.')
    result = manage(local_root(data['folder']), data['profile'], data['operation'], data['stamp'], progress_sender())
    print(json.dumps(result), flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, BadZipFile):
        print(json.dumps(dict(error='설치 파일과 여유 공간, 다른 창의 사용 여부를 확인하세요.')), flush=True)
    except Exception as exc:
        reason = str(exc) if type(exc) is ValueError else '관리 작업을 중단했습니다. 설치 상태를 확인하세요.'
        print(json.dumps(dict(error=reason)), flush=True)
