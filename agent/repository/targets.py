"""명시한 심볼·범위·파일을 버전별로 분할하고 포함 여부를 집계한다."""
from collections import defaultdict
import re
from .explorer import safe_relative
from .search import symbols
from .fragments import pieces,label


def resolve(repo, explicit, ranges, files):
    targets=[]
    for name in explicit:
        matches=symbols(repo.db,name,limit=100000)
        if not matches:
            targets.append(dict(kind='symbol',reason='심볼 미등록 또는 제외'))
        for s in matches:
            targets.append(dict(kind='symbol',path=s['path'],name=s['qualified'],start=s['start'],end=s['end']))
    for spec in ranges:
        match=re.fullmatch(r'(.+):(\d+)-(\d+)',spec)
        if not match:
            raise ValueError('범위는 경로:시작-끝 형식입니다.')
        path,lo,hi=match.groups()
        targets.append(dict(kind='range',path=path,start=int(lo),end=int(hi)))
    targets.extend(dict(kind='file',path=path) for path in files)
    for i,t in enumerate(targets):
        t['id']=i
        if 'path' not in t:
            continue
        p=safe_relative(t['path'])
        if not repo.db.execute('SELECT 1 FROM files WHERE path=?',(p,)).fetchone():
            t.pop('path')
            t['reason']='파일 미등록 또는 제외'
            continue
        size=len(repo.body(p).splitlines())
        if t['kind']=='file':
            t.update(start=1,end=size)
        if not 1<=t['start']<=t['end']<=size:
            t['reason']='빈 파일 또는 잘못된 행 범위'
    return targets


def plan(repo, targets, version, capacity, count, candidates):
    scheduled=defaultdict(set)
    for t in targets:
        if 'reason' in t:
            continue
        p=t['path']
        lines=repo.body(p).splitlines(True)
        lo,hi=t['start'],t['end']
        spans=[]
        if t['kind']=='file' and count(''.join(lines))+32>capacity:
            # 큰 파일은 질의와 일치한 정의 및 구조를 먼저 보여 준다.
            spans.extend((c['start'],min(hi,c['end'])) for c in candidates
                         if c['path']==p and c['reason'] in ('심볼 정의','BM25 검색','import 구문'))
            spans.extend((r[0],r[0]) for r in repo.db.execute(
                "SELECT start FROM symbols WHERE path=? AND kind IN ('function','class','method') ORDER BY start LIMIT 20",(p,)))
        for start,end in spans+[(lo,hi)]:
            while start<=end:
                if start in scheduled[p]:
                    start+=1
                    continue
                last=start
                while last<end and last+1 not in scheduled[p]:
                    last+=1
                cap=capacity-count(f'### {p} {version} L{last}-{last} 부분 열[99999999,99999999)\n\n')-16
                if cap<4:
                    t['reason']='예산 부족'
                    break
                for frag in pieces(''.join(lines[start-1:last]),start,max(4,cap-14),count):
                    block=f'### {p} {version} {label(frag)}\n'+frag.pop('rendered')+'\n'
                    frag.pop('text')
                    row=dict(path=p,target=t['id'],version=version,**frag)
                    yield (row,0,block,count(block))
                scheduled[p].update(range(start,last+1))
                start=last+1


def coverage(targets, entries, selected):
    missing=[]
    for i,(row,_,_,_) in enumerate(entries):
        if i not in selected:
            missing.append(dict(row,reason='예산 부족 또는 다른 배치'))
    included=[]
    absent=[]
    for t in targets:
        if 'reason' in t or any(r['path']==t['path'] and r['start']<=t['end'] and t['start']<=r['end'] for r in missing):
            absent.append(t)
        else:
            included.append(t)
    return dict(explicit_targets=targets,included_targets=included,missing_targets=absent,
                omitted_ranges=missing,request_complete=not absent)
