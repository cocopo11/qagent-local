"""버전별 변경 구간과 코드 리뷰 예산을 구성한다."""
from collections import defaultdict, deque
from .parser import PythonFacts
from contextlib import contextmanager, closing
from copy import copy
from hashlib import sha256
import sqlite3
import time
from .fragments import diff_parts, label, visible_symbols
from .graph import relink
from .targets import plan, coverage


@contextmanager
def staged_view(repo,snapshots):
    """작업 트리와 다른 행을 메모리에서만 인덱스 버전으로 교체한다."""
    for path in snapshots.get('blocked',()):
        snapshots.setdefault('overlay',{})[path]=None
    if not snapshots.get('overlay'):
        yield repo
        return
    with closing(sqlite3.connect(':memory:')) as db:
        if repo.db.in_transaction:
            raise ValueError('쓰기 트랜잭션 중에는 색인 스냅샷을 만들 수 없습니다.')
        deadline=time.monotonic()+5
        def check(status,remaining,total):
            if time.monotonic()>deadline:
                raise TimeoutError('색인 복사 제한 시간 초과')
        repo.db.backup(db,pages=128,progress=check,sleep=.025)
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        view=copy(repo)
        view.db=db
        changed={}
        for path,body in snapshots['overlay'].items():
            old=db.execute('SELECT * FROM files WHERE path=?',(path,)).fetchone()
            if old:
                changed[path]=old['module']
                view._remove(old)
            if body is not None:
                raw=body.encode()
                changed[path]=view._store(path,'0',raw,body,sha256(raw).hexdigest())
        relink(db,changed)
        db.commit()
        snapshots['different']=set()
        yield view


def review(repo, report, snapshots, candidates, budget, reserved, count, measurement, selection, batch, targets=(), focus=False, number_count=None):
    capacity=budget-sum(reserved.values())
    queue=defaultdict(deque)
    extras=[]
    changes=[]
    raw={}
    bodies={}
    fragments={}
    reserved_lines=defaultdict(set)
    db=repo.db
    changed_paths=set()
    def extra(priority,path,version,lines,start,end,reason):
        lo,hi=max(1,start),min(len(lines),end)
        if hi>=lo:
            extras.append((priority,path,version,lo,hi,lines,reason))

    paths={d['path'] for d in report['diff']}
    share=max(160,capacity//max(1,min(4,len(paths))))
    scores=defaultdict(int)
    for c in candidates:
        scores[c['path']]=max(scores[c['path']],c['score'])
    for item in sorted(report['diff'],key=lambda r: (-scores[r['path']],r['area']=='untracked')):
        path,area=item['path'],item['area']
        changed_paths.add(path)
        versions=[]
        for version,body in zip((item['before'],item['after']),snapshots[area,path]):
            bodies[item.get('old_path',path) if version==item['before'] else path,version]=body
            facts=PythonFacts(repo.id,path,body) if path.endswith('.py') else None
            versions.append((version,body.splitlines(True),facts))
        tests=[r[0] for r in db.execute("""SELECT path FROM files WHERE test AND
            (path IN (SELECT path FROM edges WHERE target_path=?) OR instr(path,?)) ORDER BY path""",
            (path,'test_'+path.split('/')[-1].split('.')[0]))
            if selection!='staged' or r[0] not in snapshots.get('different',())]
        for h in item['hunks']:
            row={k:v for k,v in item.items() if k not in ('patch','hunks')}
            row.update({k:v for k,v in h.items() if k.endswith(('_start','_end'))})
            row.update(id=len(changes),symbols=[],included_parts=[],provided=[],related_tests=tests)
            raw[row['id']]=h
            changes.append(row)
            for side,(version,lines,facts) in zip(('old','new'),versions):
                start,end=h[side+'_start'],h[side+'_end']
                if not start:
                    continue
                extra(2,path,version,lines,start-4,start-1,'변경 앞')
                extra(2,path,version,lines,end+1,end+4,'변경 뒤')
                if not facts:
                    continue
                scopes=sorted((s for s in facts.symbols if s['kind'] in ('function','method','class')
                               and s['start']<=end and s['end']>=start),key=lambda s:s['end']-s['start'])
                for sym in scopes:
                    if start<=sym['start']<=end and start<=sym['end']<=end:
                        continue
                    lo,hi=sym['start'],sym['end']
                    extra(2,path,version,lines,lo,lo,'선언')
                    if not (start<=lo and end>=hi):
                        extra(2,path,version,lines,lo,hi,'변경 정의')
                    for r in db.execute("""SELECT DISTINCT s.path,s.start,s.end,f.test FROM edges e
                      JOIN symbols s ON s.id=CASE WHEN e.owner=? THEN e.target_id ELSE e.owner END
                      JOIN files f ON f.path=s.path WHERE (e.owner=? OR e.target_id=?)
                      AND e.kind IN ('call','inherit','reference') AND s.kind!='module'""",[sym['id']]*3):
                        if selection=='staged' and r[0] in snapshots['different']:
                            continue
                        candidates.append(dict(path=r[0],start=r[1],end=r[2],score=4 if r[3] else 3,reason='호출·참조'))
                        if r[3] and r[0] not in tests:
                            tests.append(r[0])
                for e in facts.edges:
                    if e['kind']=='import':
                        extra(5,path,version,lines,e['line'],e['end'],'import')
            display=item['old_path']+' → '+path if 'old_path' in item else path
            header=f"### {display} {area} {item['before']} → {item['after']} {item['change']}\n"
            # 열, 배치 번호와 변경 부호가 들어간 실제 머리말의 최악 길이도 예약한다.
            marker_bound=f"@@ WORKTREE L99999999-99999999 부분 열[99999999,99999999) @@ [99999999/99999999]\n\n"
            reserve=count(header+marker_bound)+12
            cap=min(max(share,reserve+80),capacity)-reserve
            parts=diff_parts(item,h,cap,count)
            row['parts']=len(parts)
            for n,f in enumerate(parts,1):
                rendered=f.pop('rendered')
                f.update(part=n,hunk=row['id'])
                fragments[row['id'],n]=f
                if f['start']:
                    reserved_lines[f['path'],f['version']].update(range(f['start'],f['end']+1))
                marker=f"@@ {f['version']} {label(f)} @@ [{n}/{len(parts)}]\n"
                block=header+marker+rendered+'\n'
                queue[path].append((row,n,block,count(block)))
        # 직접 호출자를 통해 한 단계 더 거슬러 올라가 통합 테스트와 상위 API를 찾는다.
        for r in db.execute("""SELECT DISTINCT s.path,s.start,s.end,f.test FROM edges first
                JOIN edges second ON second.target_id=first.owner JOIN symbols s ON s.id=second.owner
                JOIN files f ON s.path=f.path WHERE first.target_path=? AND first.kind='call'
                AND second.kind='call' AND s.kind!='module' ORDER BY f.test DESC,s.path LIMIT 24""",(path,)):
            candidates.append(dict(path=r[0],start=r[1],end=r[2],score=4,reason='간접 호출 후보'))
            if r[3] and r[0] not in tests:
                tests.append(r[0])
        for test in tests:
            candidates.append(dict(path=test,start=1,end=100,score=4,reason='관련 테스트'))

    batches=[[]]
    remaining=capacity
    version='INDEX' if selection=='staged' else 'WORKTREE'
    entries=list(plan(repo,targets,version,capacity,count,candidates))
    def pack(entry):
        nonlocal remaining
        cost=entry[-1]
        if cost>capacity:
            raise ValueError('예약분을 줄이거나 문맥 예산을 늘리세요.')
        if cost>remaining:
            remaining=capacity
            batches.append([])
        batches[-1].append(entry)
        remaining-=cost
    for i,entry in enumerate(entries):
        entry[0]['part']=i
        pack(entry)
    # 특정 정의를 묻는 경우 연관 파일을 무관한 신규 파일보다 먼저 배치한다.
    if focus:
        primary={t.get('path') for t in targets}
        related=set()
        for c in candidates:
            path=c['path']
            if path in primary or path in related or path in queue or c['score']<85:
                continue
            lines=repo.body(path).splitlines(True)
            lo,hi=c['start'],min(len(lines),c['end'])
            block=f'### {path} {version} L{lo}-{hi}\n'+''.join(lines[lo-1:hi])+'\n'
            cost=count(block)
            if lo<=hi and cost<=remaining and remaining-cost>=capacity//3:
                pack((dict(c,version=version,end=hi),0,block,cost))
                related.add(path)
    # 파일별로 한 구간씩 순회한다. 한 파일의 나머지 조각은 다음 순서에 배치한다.
    while any(queue.values()):
        for q in queue.values():
            if not q:
                continue
            pack(q.popleft())
    if not 1<=batch<=len(batches):
        raise ValueError('문맥 배치 번호 범위 오류')
    files=defaultdict(list)
    blocks=[]
    included=set()
    covered=reserved_lines
    def add(path,version,start,end,reason,block,cost):
        files[path].append(dict(path=path,version=version,start=start,end=end,reason=reason,tokens=cost))
        blocks.append(block)
    selected=set()
    for row,n,block,cost in batches[batch-1]:
        if not n:
            if 'part' in row:
                selected.add(row['part'])
            add(row['path'],row['version'],row['start'],row['end'],row.get('reason','명시 요청'),block,cost)
            files[row['path']][-1].update({k:row[k] for k in ('partial','column','end_column') if k in row})
            covered[row['path'],row['version']].update(range(row['start'],row['end']+1))
            continue
        row.setdefault('included_parts',[]).append(n)
        row.setdefault('diff',[]).append(block)
        included.add(row['path'])
        f=fragments[row['id'],n]
        blocks.append(block)
        row['provided'].append(f)
        files[f['path']].append(dict(**{k:v for k,v in f.items() if k!='text'},reason='변경 Diff',tokens=cost,change=row['change'],old_path=row.get('old_path')))
    for row in changes:
        if len(row.get('included_parts',[]))==row['parts']:
            h=raw[row['id']]
            row.update(old_code=h['old_code'],new_code=h['new_code'])
    used=sum(e[-1] for e in batches[batch-1])
    sources={}
    fingerprints=set()
    for c in candidates:
        p=c['path']
        if selection=='staged' and p in snapshots.get('different',()):
            continue
        if c['reason']=='지정 파일':
            continue
        if p not in sources:
            sources[p]=repo.body(p).splitlines(True)
        extra(3 if c['score']>=90 else 4 if c['reason']=='관련 테스트' else min(6,c['score']),p,'INDEX' if selection=='staged' else 'WORKTREE',
              sources[p],c['start'],c['end'],c['reason'])
    skipped=[]
    for priority,p,v,lo,hi,lines,why in sorted(extras,key=lambda x:x[0]):
        if used+10>capacity:
            skipped.append(dict(reason="예산 부족"))
            break
        seen=covered[p,v]
        while lo<=hi:
            if lo in seen:
                skipped.append(dict(path=p,start=lo,reason="범위 중복"))
                while lo<=hi and lo in seen:
                    lo+=1
                continue
            stop=lo
            while stop<hi and stop+1 not in seen:
                stop+=1
            block=f'### {p} {v} L{lo}-{stop}\n'+''.join(lines[lo-1:stop])+'\n'
            cost=count(block)
            fingerprint=(p,lo,stop,tuple(lines[lo-1:stop]))
            if fingerprint in fingerprints:
                seen.update(range(lo,stop+1))
            elif used+cost<=capacity:
                fingerprints.add(fingerprint)
                add(p,v,lo,stop,why,block,cost)
                seen.update(range(lo,stop+1))
                used+=cost
            else:
                skipped.append(dict(path=p,start=lo,end=stop,reason="예산 부족"))
            lo=stop+1
    omitted=[dict(id=r['id'],path=r['path'],reason='예산 또는 다른 배치') for r in changes
             if len(r.get('included_parts',()))!=r['parts']]
    preview=''.join(blocks)
    measured=count(preview)
    if measured>capacity:
        raise ValueError('결합 예산 초과')
    known=report['complete']
    diff_complete=known and not omitted
    info=coverage(targets,entries,selected)
    def source(path,version):
        return bodies[path,version] if (path,version) in bodies else repo.body(path)
    symbols=visible_symbols(files,source)
    for row in changes:
        row['symbols']=[s for s in symbols if s['kind'] in ('function','class','method') and
                        any(not f['partial'] and f['start'] and s['path']==f['path'] and
                            s['version']==f['version'] and f['start']<=s['line']<=f['end']
                            for f in row['provided'])]
    for (identity,n),f in fragments.items():
        if n not in changes[identity]['included_parts']:
            info['omitted_ranges'].append(dict(**{k:v for k,v in f.items() if k!='text'},reason='다른 배치'))
    complete=diff_complete and info['request_complete'] and len(batches)==1
    warnings=list(report['warnings'])
    if not info['request_complete']:
        warnings.append('명시 요청 일부 또는 전체 누락. 대상과 예산 및 후속 배치를 확인하세요.')
    if omitted:
        warnings.append('다른 배치 또는 더 큰 예산 필요')
    missed=len(omitted)
    omitted.extend(info['omitted_ranges'])
    omitted.extend(skipped)
    total=len(changes)
    result=dict(project=repo.root.name,selection=selection,changes=changes,files=dict(files),
                symbols=symbols,batch_complete=bool(preview) or complete,all_batches_complete=complete,
                preview=preview,measurement=measurement,budget=budget,reserved=reserved,
                code_tokens=measured,total=measured+sum(reserved.values()),batch=batch,batch_count=len(batches),
                visible_changed_files=len(changed_paths),changed_file_coverage=len(included)/len(changed_paths) if known and changed_paths else None,
                total_changed_files=len(changed_paths) if known else None,included_changed_files=len(included),
                total_hunks=total if known else None,visible_hunks=total,included_hunks=total-missed,
                omitted_hunks=missed if known else None,omitted=omitted,
                hunk_coverage=(total-missed)/total if total and known else None,
                complete=complete,needs_more_review=not complete,
                excluded_changes=report['excluded_changes'],exclusion_reasons=report['exclusion_reasons'],
                review_coverage=report['review_coverage'] if not missed else '예산으로 일부 제외',
                warnings=warnings,diff_complete=diff_complete if report['git'] or not known else None,**info)

    if number_count:
        from .numbering import number
        return number(result,source,number_count)
    return result
