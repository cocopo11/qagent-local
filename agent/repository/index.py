"""프로젝트별 SQLite 스냅샷. 탐색과 관계 갱신은 한 트랜잭션이다."""
from collections import Counter, defaultdict
from hashlib import sha1, sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import time

from .explorer import Limits, Scan, classify, explore, git_root, project_root, repository_id
from .graph import relink
from .parser import PythonFacts

VERSION = 2
SCHEMA = (
    '''CREATE TABLE files(
        id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, stamp TEXT, hash TEXT, oid TEXT, mode TEXT,
        language TEXT, lines INTEGER, test INTEGER, entry INTEGER, config INTEGER, manifest INTEGER,
        module TEXT, error TEXT, frameworks TEXT)''',
    'CREATE INDEX by_module ON files(module)',
    '''CREATE TABLE symbols(
        id TEXT PRIMARY KEY, path TEXT REFERENCES files(path) ON DELETE CASCADE, name TEXT, qualified TEXT,
        kind TEXT, parent TEXT, start INTEGER, end INTEGER, signature TEXT, docstring TEXT, detail TEXT)''',
    'CREATE INDEX by_path ON symbols(path)',
    'CREATE INDEX by_name ON symbols(name)',
    'CREATE INDEX by_qualified ON symbols(qualified)',
    '''CREATE TABLE edges(
        id INTEGER PRIMARY KEY, path TEXT REFERENCES files(path) ON DELETE CASCADE, owner TEXT, kind TEXT,
        name TEXT, line INTEGER, col INTEGER, end INTEGER, module TEXT, member TEXT, alias TEXT, level INTEGER,
        base TEXT, target TEXT, target_id TEXT, target_path TEXT, origin TEXT, confidence TEXT, reason TEXT)''',
    'CREATE INDEX by_source ON edges(path)',
    'CREATE INDEX by_target ON edges(target_path)',
    'CREATE INDEX by_base ON edges(base)',
    'CREATE INDEX by_import ON edges(target)',
    'CREATE INDEX by_target_id ON edges(target_id)',
    'CREATE INDEX by_owner ON edges(owner)',
    "CREATE VIRTUAL TABLE search USING fts5(path, body, tokenize='unicode61')",
    'CREATE TABLE metadata(repo TEXT PRIMARY KEY, partial INTEGER)',
)
FRAMEWORKS = dict(fastapi='FastAPI', flask='Flask', django='Django', torch='PyTorch',
                  torchvision='PyTorch', tensorflow='TensorFlow', keras='Keras', sklearn='scikit-learn',
                  transformers='Transformers', react='React', next='Next.js', express='Express',
                  pytorch_lightning='PyTorch Lightning', datasets='Hugging Face Datasets')
FRAMEWORKS['scikit-learn'] = 'scikit-learn'


def frameworks(lang, body, facts, manifest):
    evidence = {}
    if facts:
        for e in facts.edges:
            if e['kind'] == 'import' and e['level'] == 0:
                key = e['module'].split('.')[0]
                if key in FRAMEWORKS:
                    evidence[FRAMEWORKS[key]] = 'import 구문'
    if manifest or lang in ('JavaScript', 'TypeScript'):
        for key, name in FRAMEWORKS.items():
            if manifest:
                pattern = r'''(?im)(?:^\s*|["'])'''+key+r'''(?=["'\s><=~\[;:]|$)'''
            else:
                pattern = r'''(?:from\s+|(?:import|require)\s*\(?\s*)['"]'''+key+r'''(?:/|['"])'''
            if re.search(pattern, body):
                evidence[name] = '의존성 표기' if manifest else '구문 패턴'
    return evidence


def cache_file(root, home):
    home = home or os.environ.get('QAGENT_HOME')
    if home is None:
        cache = Path.home()/'.cache'
        if os.access(cache if cache.exists() else cache.parent, os.W_OK):
            home = cache/'qagent'
        else:
            # 쓰기 불가능한 홈에서는 사용자별 비공개 임시 경로를 쓴다.
            home = Path('/tmp')/f'qagent-{os.getuid()}'
            if home.is_symlink() or home.resolve().is_relative_to(root):
                raise ValueError('프로젝트 외부의 QAGENT_HOME을 지정하세요.')
            home.mkdir(mode=0o700, exist_ok=True)
            if home.stat().st_uid != os.getuid() or home.stat().st_mode & 0o077:
                raise ValueError('비공개 QAGENT_HOME을 지정하세요.')
    home = Path(home).expanduser().resolve()
    if home.is_relative_to(root):
        raise ValueError('QAGENT_HOME은 프로젝트 밖에 두세요.')
    folder = home/repository_id(root)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if folder.is_symlink() or folder.stat().st_uid != os.getuid() or folder.stat().st_mode & 0o077:
        raise ValueError('인덱스 폴더는 본인만 접근 가능해야 합니다.')
    path = folder/'index.sqlite3'
    if path.is_symlink() or (path.exists() and (path.stat().st_nlink != 1 or path.stat().st_mode & 0o077)):
        raise ValueError('안전하지 않은 인덱스 경로입니다.')
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600))
    return path


def git_oid(data):
    return sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()


class Repository:
    def __init__(self, path, home=None, limits=Limits()):
        self.root = project_root(path)
        self.id = repository_id(self.root)
        self.limits = limits
        self.path = cache_file(self.root, home)
        self.db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute('PRAGMA secure_delete=ON')
        self.db.execute('PRAGMA temp_store=MEMORY')
        self.scan = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.db.close()

    def _schema(self, rebuild):
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        if version == 1:
            rebuild = True
        if version not in (0, VERSION) and not rebuild:
            raise ValueError('인덱스 버전이 다릅니다. index --rebuild가 필요합니다.')
        if rebuild or version == 0:
            for table in ('edges', 'symbols', 'search', 'files', 'metadata'):
                self.db.execute('DROP TABLE IF EXISTS '+table)
            for statement in SCHEMA:
                self.db.execute(statement)
            if sqlite3.sqlite_version_info >= (3, 42, 0):
                self.db.execute("INSERT INTO search(search,rank) VALUES('secure-delete',1)")
            self.db.execute('INSERT INTO metadata VALUES (?,0)', (self.id,))
            self.db.execute(f'PRAGMA user_version={VERSION}')
        elif self.db.execute('SELECT repo FROM metadata').fetchone()[0] != self.id:
            raise ValueError('프로젝트 식별자 불일치')

    def _store(self, path, stamp, data, body, digest):
        lang, test, entry, config, manifest = classify(path, body)
        facts = PythonFacts(self.id, path, body) if lang == 'Python' else None
        module = facts.module if facts else None
        flags = frameworks(lang, body, facts, manifest)
        mode = '100755' if int(stamp.split(':')[-1]) & 0o100 else '100644'
        cursor = self.db.execute('''INSERT INTO files(path,stamp,hash,oid,mode,language,lines,test,entry,
            config,manifest,module,error,frameworks) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (path, stamp, digest, git_oid(data), mode, lang, len(body.splitlines()), test,
             entry or bool(facts and facts.entry), config, manifest, module, facts.error if facts else None,
             json.dumps(flags, ensure_ascii=False)))
        self.db.execute('INSERT INTO search(rowid,path,body) VALUES(?,?,?)', (cursor.lastrowid, path, body))
        if facts:
            self.db.executemany('''INSERT INTO symbols VALUES
                (:id,:path,:name,:qualified,:kind,:parent,:start,:end,:signature,:docstring,:detail)''',
                (dict(s, path=path, detail=json.dumps(s['detail'], ensure_ascii=False)) for s in facts.symbols))
            self.db.executemany('''INSERT INTO edges(path,owner,kind,name,line,col,end,module,member,alias,level)
                VALUES (:path,:owner,:kind,:name,:line,:col,:end,:module,:member,:alias,:level)''',
                (dict(e, path=path) for e in facts.edges))
        return module

    def _remove(self, row):
        self.db.execute('DELETE FROM search WHERE rowid=?', (row['id'],))
        self.db.execute('DELETE FROM files WHERE id=?', (row['id'],))

    def update(self, rebuild=False, verify=False, *, check_cancel=None):
        start = time.perf_counter()
        scan = Scan()
        self.db.execute('BEGIN IMMEDIATE')
        try:
            existing = self.db.execute('PRAGMA user_version').fetchone()[0]
            self._schema(rebuild)
            old = {r['path']: r for r in self.db.execute('SELECT id,path,stamp,hash,module FROM files')}
            stamps = {} if verify else {p: r['stamp'] for p, r in old.items()}
            changes = {}
            added = defaultdict(list)
            counts = Counter(added=0, modified=0, deleted=0, reused=0, renamed=0)
            observed = {}
            for path, stamp, data, body in explore(self.root, self.limits, scan, stamps):
                if check_cancel:
                    check_cancel()
                # 디렉터리 열거 중 같은 경로가 반복돼도 이중 삽입하지 않는다.
                fingerprint = (stamp, sha256(data).hexdigest() if data is not None else None)
                if path in observed:
                    if observed[path] != fingerprint:
                        raise ValueError('탐색 중 파일이 변경되어 기존 색인을 유지합니다.')
                    continue
                observed[path] = fingerprint
                previous = old.pop(path, None)
                digest = fingerprint[1]
                if data is None or (previous and previous['hash'] == digest):
                    if data is not None and stamp != previous['stamp']:
                        mode = '100755' if int(stamp.split(':')[-1]) & 0o100 else '100644'
                        self.db.execute('UPDATE files SET stamp=?,mode=? WHERE path=?', (stamp, mode, path))
                    counts['reused'] += 1
                    continue
                if previous:
                    self._remove(previous)
                    counts['modified'] += 1
                else:
                    added[digest].append(path)
                    counts['added'] += 1
                changes[path] = self._store(path, stamp, data, body, digest)
            if scan.truncated and existing:
                raise ValueError('탐색 한도 초과로 기존 인덱스를 유지했습니다. --max-files를 늘리세요.')
            renames = []
            for path, row in old.items():
                self._remove(row)
                changes[path] = row['module']
                if added[row['hash']]:
                    renames.append(dict(old=path, new=added[row['hash']].pop(), evidence='동일 해시 후보'))
                    counts['renamed'] += 1
                    counts['added'] -= 1
                else:
                    counts['deleted'] += 1
            if check_cancel:
                check_cancel()
            linked = relink(self.db, changes)
            self.db.execute('UPDATE metadata SET partial=?', (scan.truncated,))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        self.scan = scan
        return dict(repository_id=self.id, schema=VERSION, **counts, renames=renames,
                    relinked=linked, scan=scan.stats(), size_bytes=self.path.stat().st_size,
                    seconds=round(time.perf_counter()-start, 6))

    def body(self, path):
        row = self.db.execute('SELECT body FROM search WHERE rowid=(SELECT id FROM files WHERE path=?)',
                              (path,)).fetchone()
        if not row:
            raise ValueError('인덱스에 없는 경로입니다.')
        return row[0]

    def tree(self):
        return [r[0] for r in self.db.execute('SELECT path FROM files ORDER BY path')]

    def overview(self):
        languages = {}
        evidence = defaultdict(list)
        groups = dict(config=[], manifest=[], entry=[], test=[])
        errors = []
        top = Counter()
        for row in self.db.execute('SELECT * FROM files ORDER BY path'):
            path = row['path']
            top[path.partition('/')[0] if '/' in path else '.'] += 1
            lang = languages.setdefault(row['language'], dict(files=0, lines=0))
            lang['files'] += 1
            lang['lines'] += row['lines']
            for k in groups:
                if row[k]:
                    groups[k].append(path)
            if row['error']:
                errors.append(dict(path=path, error=row['error']))
            for name, kind in json.loads(row['frameworks']).items():
                evidence[name].append(dict(path=path, evidence=kind))
        return dict(name=self.root.name, repository_id=self.id, git=git_root(self.root),
                    files=sum(top.values()), directories=dict(top), languages=languages, **groups,
                    framework_candidates=dict(evidence), errors=errors,
                    symbols=self.db.execute('SELECT count(*) FROM symbols').fetchone()[0],
                    relations=self.db.execute('SELECT count(*) FROM edges').fetchone()[0],
                    scan=self.scan.stats())
