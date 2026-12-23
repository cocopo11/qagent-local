"""FTS5 BM25, 심볼 검색, 안전하게 선별된 텍스트에 대한 행 검색."""
from bisect import bisect_right
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import math

from .graph import references


def symbols(db, query, kind=None, limit=30, partial=False):
    if partial:
        match = 'instr(lower(s.name),lower(?)) OR instr(lower(s.qualified),lower(?))'
        params = [query, query]
    else:
        match = 's.id=? OR s.name=? OR s.qualified=?'
        params = [query]*3
    sql = f'''SELECT s.*,f.hash,m.repo AS repository_id FROM symbols s JOIN files f USING(path)
              CROSS JOIN metadata m WHERE ({match})'''
    if kind:
        sql += ' AND s.kind=?'
        params.append(kind)
    sql += ' ORDER BY (s.name=? OR s.qualified=?) DESC, length(s.name),s.path,s.start LIMIT ?'
    results = []
    for row in db.execute(sql, (*params, query, query, limit)):
        item = dict(row)
        item['detail'] = json.loads(item['detail'])
        results.append(item)
    return results


def keywords(db, query, limit=30):
    # 인용된 단어만 결합해 FTS 구문 주입을 방지한다.
    tokens = list(dict.fromkeys(re.findall(r'[^\W_]+(?:_[^\W_]+)*', query)))[:24]
    if not tokens:
        return []
    match = ' OR '.join('"'+word+'"' for word in tokens)
    rows = db.execute("""SELECT path,bm25(search,5.0,1.0) AS rank,
                         snippet(search,1,'[',']','…',16) AS excerpt,
                         highlight(search,1,char(1),char(2)) AS highlighted
                         FROM search WHERE search MATCH ? ORDER BY rank,path LIMIT ?""", (match, limit))
    hits = []
    for r in rows:
        body = r['highlighted']
        pos = max(0,body.find('\x01'))
        hits.append(dict(path=r['path'], line=body.count('\n',0,pos)+1,
                         score=-r['rank'], excerpt=r['excerpt'][:400]))
    return hits


def _batches(db):
    paths, starts, texts = [], [], []
    count = size = 0
    for path, body in db.execute('SELECT path,body FROM search ORDER BY path'):
        if not body:
            continue
        paths.append(path)
        starts.append(count)
        text = body if body.endswith('\n') else body+'\n'
        count += text.count('\n')
        texts.append(text)
        size += len(text)
        if size > 1024*1024:
            yield paths, starts, ''.join(texts)
            paths, starts, texts = [], [], []
            count = size = 0
    if texts:
        yield paths, starts, ''.join(texts)


# 표준 re도 별도 프로세스에서 실행한다. 정규식 한 건이 중단되지 않아도 부모가 종료할 수 있다.
WORKER = """
import re,sys
try:
    pattern=re.compile(sys.argv[1])
except (re.error,OverflowError,RecursionError):
    sys.exit(2)
remaining=int(sys.argv[2])
for n,line in enumerate(sys.stdin.buffer,1):
    text=line.decode().rstrip(chr(10))
    if pattern.search(text):
        print(n, text[:400],sep=':',flush=True)
        remaining-=1
        if not remaining:
            break
"""


def _lines(db, query, is_regex, limit, rg, timeout):
    results=[]
    if not math.isfinite(timeout) or timeout<=0:
        raise ValueError('검색 제한 시간은 양수여야 합니다.')
    deadline=time.monotonic()+timeout
    if not query or '\n' in query or '\0' in query or len(query)>2048:
        return results,'invalid_pattern'
    if rg:
        cmd=[rg,'--no-config','--color=never','--no-heading','--no-filename','-n']
        if not is_regex:
            cmd.append('-F')
    else:
        cmd=[sys.executable,'-I','-S','-X','utf8','-c',WORKER,query if is_regex else re.escape(query)]
    try:
        for paths,starts,text in _batches(db):
            left=str(limit+1-len(results))
            args=cmd+(['-m',left,'-e',query,'-'] if rg else [left])
            remaining=deadline-time.monotonic()
            if remaining<=0:
                return results,'timeout'
            expired=False
            try:
                proc=subprocess.run(args,input=text.encode(),capture_output=True,cwd='/',
                                    env={'LC_ALL':'C.UTF-8'},timeout=remaining)
                if proc.returncode not in ((0,1) if rg else (0,)):
                    return results,'invalid_pattern' if proc.returncode==2 else 'error'
                output=proc.stdout
            except subprocess.TimeoutExpired as exc:
                expired=True
                output=exc.output or b''
            for value in output.decode(errors='replace').split('\n')[:-1]:
                n,excerpt=value.split(':',1)
                n=int(n)-1
                i=bisect_right(starts,n)-1
                if len(results)>=limit:
                    return results,'limit'
                results.append(dict(path=paths[i],line=n-starts[i]+1,excerpt=excerpt.rstrip('\r')[:400]))
            if expired or time.monotonic()>deadline:
                return results,'timeout'
    except KeyboardInterrupt:
        return results,'cancelled'
    return results,'ok'


def search(repo, query, mode='keyword', limit=30, use_rg=True, timeout=5):
    db = repo.db
    engine = 'SQLite'
    if mode == 'intent':
        from .intent import rank
        return dict(engine='AST·식별자·BM25',hits=rank(repo,query,limit))
    if mode == 'keyword':
        engine = 'FTS5 BM25'
        hits = keywords(db, query, limit)
    elif mode == 'file':
        hits = [dict(r) for r in db.execute('''SELECT path,language,lines FROM files
            WHERE instr(lower(path),lower(?)) ORDER BY length(path),path LIMIT ?''', (query, limit))]
    elif mode in ('function', 'class', 'method', 'definition'):
        hits = symbols(db, query, None if mode == 'definition' else mode, limit, mode != 'definition')
    elif mode in ('reference','import','call','inherit'):
        hits = references(db, query, None if mode == 'reference' else mode, limit)
    elif mode in ('literal', 'regex'):
        rg = shutil.which('rg') if use_rg else None
        if rg and (not os.path.isabs(rg) or Path(rg).resolve().is_relative_to(repo.root)):
            rg = None
        engine = 'ripgrep' if rg else 'Python'
        hits,status=_lines(db,query,mode=='regex',min(10000,limit),rg,timeout)
        return dict(engine=engine,hits=hits,status=status,complete=status=='ok',
                    partial=bool(hits) and status!='ok')
    else:
        raise ValueError('알 수 없는 검색 방식입니다.')
    return dict(engine=engine, hits=hits)
