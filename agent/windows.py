"""Windows read-only entry point. One bounded JSON request, no project imports."""
import contextlib
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time

if __name__ == '__main__':
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        raise SystemExit(2)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.repository.explorer import (safe_relative, path_policy, ignored, rules,
                                       text_reason, SECRET, source_candidate)
from agent.repository.graph import impact, relink
from agent.repository.index import Repository
from agent.why import build, digest, require

MAX_FILE = 250_000
MAX_BYTES = 16 * 1024**2
MAX_FILES = 2000
SAMPLES = {'balance.py', 'batch.py', 'ledger.py', '접수.py', 'test_batch.py'}
UNSAFE = re.compile(r'[:\u202a-\u202e\u2066-\u2069]|[. ]$|^(?:con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\.|$)', re.I)


def relative(name):
    safe_relative(name)
    require(not any(UNSAFE.search(p) for p in name.split('/')), '허용되지 않는 경로입니다.')
    return name


def plain(path, directory):
    info = path.lstat()
    require(not getattr(info, 'st_file_attributes', 0) & 0x400, '링크와 Junction은 분석하지 않습니다.')
    require(stat.S_ISDIR(info.st_mode) if directory else
            stat.S_ISREG(info.st_mode) and info.st_nlink == 1, '실제 폴더와 단일 파일만 읽습니다.')
    return info


@contextlib.contextmanager
def pinned(path, directory, *, readonly=False):
    """Keep parent directories open without delete sharing during descent."""
    plain(path, directory)
    if os.name != 'nt':  # portable CPU tests
        yield None
        return
    import ctypes as c
    from ctypes import wintypes as w
    kernel = c.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR,w.DWORD,w.DWORD,w.LPVOID,w.DWORD,w.DWORD,w.HANDLE)
    create.restype = w.HANDLE
    # OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS
    handle = create(str(path), 0x80 if directory else 0x80000000, 1 if readonly else 3, None, 3, 0x02200000, None)
    if handle == w.HANDLE(-1).value:
        raise OSError('파일 잠금 또는 권한을 확인하세요.')
    try:
        result = c.create_unicode_buffer(32768)
        count = kernel.GetFinalPathNameByHandleW(w.HANDLE(handle), result, len(result), 0)
        require(0 < count < len(result) and result.value.removeprefix('\\\\?\\').casefold() == str(path).casefold(),
                '프로젝트 외부 경로입니다.')
        plain(path, directory)
        yield w.HANDLE(handle)
    finally:
        kernel.CloseHandle(w.HANDLE(handle))


def read_regular(path, limit):
    with pinned(path, False) as handle:
        if handle is None:
            with path.open('rb') as stream:
                return stream.read(limit + 1)
        import ctypes as c
        from ctypes import wintypes as w
        buf = c.create_string_buffer(limit + 1)
        n = w.DWORD()
        if not c.WinDLL('kernel32').ReadFile(handle, buf, len(buf), c.byref(n), None):
            raise OSError('파일을 읽을 수 없습니다.')
        return buf.raw[:n.value]


def project(folder, check):
    root = Path(folder)
    require(root.is_absolute() and '..' not in root.parts and root.parent != root,
            '드라이브 전체 대신 프로젝트 폴더를 선택하세요.')
    if os.name == 'nt':
        import ctypes
        require(re.fullmatch('[a-zA-Z]:', root.drive) and
                ctypes.windll.kernel32.GetDriveTypeW(root.anchor) == 3, '로컬 고정 드라이브를 선택하세요.')
        relative(root.relative_to(root.anchor).as_posix())
    bodies = {}
    visited = total = excluded = 0

    def walk(folder, base, parents):
        nonlocal visited, total, excluded
        check()
        require(base.count('/') <= 40, '폴더가 너무 깊습니다. 하위 프로젝트를 선택하세요.')
        patterns = [p.copy() for p in parents]
        for i, name in enumerate(('.gitignore', '.qagentignore')):
            try:
                data = read_regular(folder/name, 131072)
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                raise ValueError('제외 설정을 안전하게 읽을 수 없습니다.') from None
            require(len(data) <= 131072, '제외 설정 크기 초과')
            patterns[i].extend(rules(data.decode('utf-8-sig').casefold(), base.casefold()))
        with os.scandir(folder) as entries:
            seen = set()
            for item in entries:
                check()
                visited += 1
                require(visited <= 25000, '탐색 한도를 초과했습니다. 하위 폴더를 선택하세요.')
                rel = base + item.name
                key = rel.casefold()
                require(key not in seen, '대소문자만 다른 파일이 있습니다.')
                seen.add(key)
                path = folder/item.name
                try:
                    relative(rel)
                    directory = item.is_dir(follow_symlinks=False)
                    if path_policy(rel, directory) or any(ignored(key, directory, group) for group in patterns):
                        continue
                    if directory:
                        plain(path, True)
                    elif key.endswith('.py'):
                        if plain(path, False).st_size > MAX_FILE:
                            excluded += 1
                            continue
                        data = read_regular(path, MAX_FILE)
                    else:
                        continue
                except (ValueError, OSError):
                    excluded += 1
                    continue
                if directory:
                    with pinned(path, True):
                        walk(path, rel+'/', patterns)
                    continue
                body, reason = text_reason(data)
                if reason or len(data)>MAX_FILE or not source_candidate(rel, body):
                    excluded += 1
                    continue
                total += len(data)
                require(total <= MAX_BYTES and len(bodies)<MAX_FILES,
                        '색인 한도는 Python 파일 2,000개, 합계 16 MiB입니다. 하위 폴더를 여세요.')
                bodies[rel] = body
    with contextlib.ExitStack() as stack:
        for part in (*reversed(root.parents), root):
            if part != Path(root.anchor):
                stack.enter_context(pinned(part, True))
        walk(root, '', [[], []])
    # Preserve the same internal-project exclusions as the offline tool view.
    if {'agent/local/ask.py','agent/repository/context.py','agent/repository/review.py'} <= bodies.keys():
        bodies = {p:b for p,b in bodies.items() if not p.casefold().startswith(
            ('tests/','agent/diagnostics/','agent/corpus/','agent/study/')) and p.casefold() not in
            {'build.py','agent/validation_v1.py','agent/local/bench.py','agent/local/longbench.py'}}
    return bodies, excluded


class Snapshot(Repository):
    def __init__(self, bodies, check):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA temp_store=MEMORY')
        self.id = 'local'
        self._schema(False)
        changed = {}
        for name, body in bodies.items():
            check()
            data = body.encode()
            changed[name] = self._store(name, '0', data, body, sha256(data).hexdigest())
        relink(self.db, changed)
        self.db.execute('PRAGMA query_only=ON')


class Request:
    def __init__(self):
        self.deadline = time.monotonic() + 22

    def check(self):
        require(time.monotonic() < self.deadline, '시간 한도 초과 · 더 작은 폴더를 선택하세요.')

    def link_stamp(self):
        return self.project

    def run(self, p):
        op = p['op']
        require(op in ('doctor','index','search','why','impact','locate','sample','context','proposal','examples','recovery','projectTests',
                       'whyFile','scope','diffPlan','explainDiff','reviewContext','reviewResult'), '읽기 전용 기능만 사용할 수 있습니다.')
        if op=='examples':
            from agent.win_examples import compare
            return compare(p['original'], p['candidate'], p['cases'])
        if op == 'doctor':
            with contextlib.closing(sqlite3.connect(':memory:')) as db:
                db.execute('CREATE VIRTUAL TABLE probe USING fts5(body)')
            return dict(python=sys.version.split()[0], platform=sys.platform, bits=64 if sys.maxsize>2**32 else 32,
                        sqlite=sqlite3.sqlite_version, fts5=True, isolated=bool(sys.flags.isolated), pid=os.getpid())
        if op == 'sample':
            bodies = p['bodies']
            require(set(bodies) == SAMPLES and all(not text_reason(b.encode())[1] for b in bodies.values()), '예제 손상')
            excluded = 0
        else:
            bodies, excluded = project(p['folder'], self.check)
        self.project = digest(json.dumps({k:digest(b) for k,b in bodies.items()}, sort_keys=True))
        query = p.get('text','').strip()
        require(len(query)<=2000 and not SECRET.search(query), '질문의 길이와 민감 정보를 확인하세요.')
        with Snapshot(bodies, self.check) as repo:
            self.repo = repo
            db = repo.db
            meta = dict(files=len(bodies), excluded=excluded, stamp=self.project,
                        functions=db.execute("SELECT count(*) FROM symbols WHERE kind IN ('function','method')").fetchone()[0],
                        errors=db.execute("SELECT count(*) FROM files WHERE error IS NOT NULL AND error!=''").fetchone()[0])
            if op in ('scope','diffPlan','explainDiff','reviewContext','reviewResult'):
                from agent.win_review import scope
                return scope(self,p,bodies,meta,query)
            if op == 'index':
                return meta
            if op == 'search':
                q = query.casefold()
                require(len(q)<=150, '검색어는 150자 이내로 입력하세요.')
                rows = []
                for f in sorted(bodies):
                    if q in f.casefold():
                        rows.append(dict(path=f, line=1, label='파일'))
                    if len(rows)>=30: break
                for f, n, line in db.execute("SELECT path,qualified,start FROM symbols WHERE kind IN ('class','function','method') ORDER BY path,start"):
                    if q in n.casefold():
                        rows.append(dict(path=f, line=line, label=n))
                    if len(rows)>=80: break
                return dict(meta, links=rows)
            path = relative(p['path'].replace('\\','/'))
            path = next((k for k in bodies if k.casefold()==path.casefold()), None)
            require(path is not None, '색인에 없는 파일입니다. 경로, 링크, 제외 규칙과 인코딩을 확인하세요.')
            if op=='recovery':
                # Re-read under directory handles to include the UTF-8 BOM in the byte identity.
                target=Path(p['folder'])/path
                with contextlib.ExitStack() as stack:
                    for parent in reversed(target.parents):
                        if parent!=Path(target.anchor):
                            stack.enter_context(pinned(parent,True))
                    raw=read_regular(target,MAX_FILE)
                require(len(raw)<=MAX_FILE and text_reason(raw)[0]==bodies[path], '저장된 파일이 변경됐습니다.')
                return dict(path=path,body=bodies[path],stamp=self.project,bom=raw.startswith(b'\xef\xbb\xbf'),
                            raw=sha256(raw).hexdigest())
            if op=='projectTests':
                from agent.win_project import snapshot
                require(self.project==p['stamp'], '프로젝트가 변경됐습니다. 새 제안을 요청하세요.')
                return snapshot(bodies,path,self.project,excluded)
            if op=='locate':
                require(self.project==p['stamp'], '근거가 변경됐습니다. 다시 분석하세요.')
                return dict(path=path, body=bodies[path])
            if op=='whyFile':
                require(bodies[path].strip(),'파일에 분석할 코드가 없습니다.')
                result,_=build(self,self,dict(path=path,text=query,level=p.get('level','developer')),snapshot=True)
                return dict(meta,items=result['items'],links=result['links'],target=result['target'],calculated=result['calculated'])
            cursor = p['cursor']
            require(type(cursor) is int and cursor>0, '함수 안에서 선택하세요.')
            if op in ('context','proposal'):
                from agent.win_proposal import prepare
                from agent.win_review import reviewable
                require(reviewable(path),'테스트 또는 정답 파일은 전송하지 않습니다.')
                return prepare(p,bodies[path],query,self.project)
            if op=='impact':
                row = db.execute("SELECT id FROM symbols WHERE path=? AND start<=? AND end>=? AND kind IN ('class','function','method') ORDER BY end-start", (path,cursor,cursor)).fetchone()
                changes = impact(db, row[0] if row else path, 50)
                links = [dict(path=c['path'],line=c['line'],label='호출 · '+str(c['caller'])) for c in changes['callers']]
                links.extend(dict(path=c['path'],line=1,label='영향 후보 · '+c['via']+' 경유') for c in changes['candidates'])
                return dict(meta, links=links, text=changes['confidence'])
            result,_ = build(self,self,dict(path=path,cursor=cursor,text=query,level=p.get('level','developer'),focus=p.get('focus','why')),snapshot=True)
            return dict(meta,items=result['items'],links=result['links'],calculated=result['calculated'],text=result['text'])


if __name__ == '__main__':
    try:
        if sys.platform == 'win32':
            require(sys.maxsize > 2**32 and sys.version_info[:2] in {(3,12),(3,13),(3,14)},
                    '공식 Windows Python 3.12~3.14 x64를 설치하세요.')
        msg = json.loads(sys.stdin.buffer.read(1000000))
        out = Request().run(msg)
    except sqlite3.Error:
        out = {'error':'SQLite FTS5를 지원하는 공식 Python 설치를 확인하세요.'}
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, SyntaxError) as exc:
        out = {'error':str(exc) if type(exc) is ValueError and not SECRET.search(str(exc)) else '폴더 접근 권한과 Python 파일을 확인하세요.'}
    sys.stdout.buffer.write(json.dumps(out,ensure_ascii=False).encode('utf-8'))
