"""한 세션에서만 유지하는 검증 기록과 제한된 후보 탐색."""
from copy import deepcopy
from dataclasses import replace
import unicodedata
import re
import time
from agent.local.provider import count
from agent.repository.graph import references
from agent.terminal.loop import complete
from agent.terminal.tools import compact
from .sandbox import LinuxPython,environment,digest,outcome
from .project import snapshot,proposal,compare,protected_test,violations,execute,inspect


def identity_conflict(request,files,tests,failures):
    """명시한 항등 계약을 깨는 수정은 중지하고 실패 테스트를 사용자에게 돌려준다."""
    if not re.search(r'입력(?:값)?[을를]?\s*그대로\s*반환',request):return False
    import ast
    try:
        names={n.name for source in files.values() for n in ast.parse(source).body
               if isinstance(n,ast.FunctionDef) and len(n.args.args)==1 and not n.decorator_list
               and isinstance(n.body[-1],ast.Return) and isinstance(n.body[-1].value,ast.Name)
               and n.body[-1].value.id==n.args.args[0].arg and len(n.body)==1+int(ast.get_docstring(n) is not None)}
        for path in {p for r in errors(failures) for p,_ in r['issue']['frames'] if p in tests and protected_test(p)}:
            for n in ast.walk(ast.parse(tests[path])):
                if not (isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='assertEqual' and len(n.args)==2):continue
                call,expected=n.args
                if (isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id in names
                    and len(call.args)==1 and isinstance(call.args[0],ast.Constant) and isinstance(expected,ast.Constant)
                    and call.args[0].value!=expected.value):return True
    except (SyntaxError,ValueError,RecursionError):pass
    return False


def failed(r):
    return {x['name'] for x in r['tests'] if x['status'] in ('fail','error')}


def errors(r):
    return [x for x in r['tests'] if x['issue']]


def passed(result):
    return result['state']=='done' and result['total']>0 and result['counts']['pass']==result['total']


def analysis(repo,v,result):
    items=[]
    for test in errors(result)[:8]:
        issue=test['issue']
        items.append(dict(test=test['name'],**issue))
    callers=[]
    if v:
        symbols=set(v.plan.focus.values())
        for e in items:
            for p,line in e['frames']:
                if p in v.files:
                    symbols.update(r[0] for r in repo.db.execute(
                        'SELECT qualified FROM symbols WHERE path=? AND start<=? AND end>=? ORDER BY end-start LIMIT 2',
                        (p,line,line)))
        for symbol in sorted(symbols)[:6]:
            callers.extend([r['path'],r['line'],r['caller']] for r in references(repo.db,symbol,'call',limit=6))
    return dict(errors=items,callers=callers,scope=list(v.files) if v else [],
                plan='최초 요청과 실패 위치 대조, 허용 구현만 최소 변경하고 같은 테스트 재실행')


def validate_variant(base,v):
    all_files={**base.files,**v.files}
    if len({unicodedata.normalize('NFC',p).casefold() for p in all_files})!=len(all_files):
        return ['경로 별칭']
    if any(p not in base.files and v.plan.targets[p] for p in v.files):
        return ['누락된 원본']
    flags=violations(base.files,v.files)
    if any(protected_test(p) for p in v.files) and v.plan.action!='testgen' and not re.search(
            r'테스트|\btests?\b|test_|_test\.',v.plan.request,re.I):
        flags.append('명시적 테스트 변경 요청 없음')
    return flags


def stage(base,v,run):
    flags=validate_variant(base,v)
    separate={p:b for p,b in v.files.items() if protected_test(p)}
    implementation={p:b for p,b in v.files.items() if not protected_test(p)}
    current=replace(base,files={**base.files,**implementation})
    if any(x!='기존 테스트 변경' for x in flags):
        return outcome('guard',warnings=flags),None,flags
    independent=run(current)
    extra=None
    if separate and independent['state'] in ('done','empty'):
        proposed=replace(current,files={**current.files,**separate})
        extra=run(proposed)
        extra['proposal_tests']=list(separate)
    return independent,extra,flags


def explain(result):
    return f"{result['message']} · {result['total']}건 "+compact(result['counts'])+f" · {result.get('elapsed',0):.2f}초"


def run(t,v=None,attempts=0,say=print,*,model=None,engine=None,cancel=lambda:False,budget=48000,seconds=180):
    if type(attempts)!=int or not 0<=attempts<=3 or attempts and not v:
        raise ValueError('수정할 제안과 최대 1~3회 지정')
    book=t.proposals
    repo=t.repo
    if v:
        proposal(repo,book,v)
        if attempts and book.get(v.id) is not v:
            raise ValueError('최신 버전만 자동 수정할 수 있습니다.')
    base=snapshot(repo)
    if v: proposal(repo,book,v)
    engine=engine or LinuxPython()
    start=time.monotonic()
    deadline=start+seconds
    key=f'R{len(t.runs)+1:03}'
    record=dict(schema=1,id=key,project=repo.id,operation='fix' if attempts else 'test',created=int(time.time()),
                environment=environment(),snapshot=base.hash,scope=base.info,proposal=v.label if v else '',
                selected=v.label if v else '',attempts=[],metrics=dict(input=0,output=0,inference=0.0),
                verified=False,reason='미완료',unverified=['외부 의존 서비스','미수집 경로','기능 전체','동적 테스트의 진위'])
    if v:
        record.update(request_hash=digest(v.plan.request),seal=book.seals[v.label],
                      original_hash=digest(v.original),proposal_hash=digest(v.files),ops_hash=digest(v.ops))
    t.runs[key]=record
    start_env=record['environment']
    def checked(s):
        if cancel(): raise KeyboardInterrupt
        left=deadline-time.monotonic()
        if left<=0: raise TimeoutError
        return execute(s,engine,timeout=min(8,left),cancel=cancel)
    def fresh():
        return environment()==start_env and snapshot(repo).hash==base.hash and t.proposals is book
    def generate(message,limit,**opts):
        m=record['metrics']
        if m['input']+m['output']+count(message)+limit>budget:
            raise ValueError('토큰 예산 소진')
        left=int(deadline-time.monotonic())
        if left<1: raise TimeoutError
        if cancel(): raise KeyboardInterrupt
        began=time.monotonic()
        raw,stats=(model or complete)(message,limit,timeout=min(left,90),**opts)
        m['input']+=stats.get('input_tokens',count(message))
        m['output']+=stats.get('generated',count(raw))
        m['inference']+=time.monotonic()-began
        if m['input']+m['output']>budget:
            raise ValueError('토큰 예산 소진')
        if deadline<time.monotonic(): raise TimeoutError
        return raw,stats
    try:
        say(f'{key} · WORKTREE 기준선 검사 · {len(base.files)}개 Python 파일')
        before=record['baseline']=checked(base)
        say(explain(before))
        if before['state'] not in ('done','empty') or not v:
            record['reason']=before['message']
            record['verified']=not v and passed(before)
            return record
        say('제안 검사 · '+v.label)
        result,extra,flags=stage(base,v,checked)
        record.update(initial=result,final=result,supplement=extra,flags=flags,delta=compare(before,result))
        say(explain(result))
        if extra:
            say('제안 테스트 포함 별도 실행 · '+explain(extra))
        if flags or any(protected_test(p) for p in v.files):
            record['unverified'].append('생성 기대값의 타당성')
            if extra:
                record['delta']=compare(before,extra)
            if record['delta']['regression']:
                record['reason']='기존 정상 테스트 회귀 · 제안 검증 실패'
            elif failed(result) or extra and failed(extra):
                record['reason']='기존 또는 추가 테스트 실패 · 제안 검증 실패'
            else:
                record['reason']='기존 기준 보호 · 테스트 변경은 자동 수정 대상에서 제외 · 기대값 독립 검토 필요'
            return record
        seen={digest(v.files)}
        patterns=set()
        for n in range(1,attempts+1):
            delta=record['delta']
            if result['state']!='done' or not failed(result) or delta['missing'] or delta['skipped']:
                break
            if identity_conflict(v.plan.request,v.files,base.files,result):
                record['reason']='요구사항과 기존 테스트 충돌 후보 · 입력 그대로 반환 조건을 확인하세요. 자동 수정 중지'
                break
            pattern=digest(errors(result))
            if pattern in patterns:
                record['reason']='동일 실패 반복'
                break
            patterns.add(pattern)
            if not fresh(): raise ValueError('기준 변경')
            proposal(repo,book,v)
            data=analysis(repo,v,result)
            row=dict(number=n,parent=v.label,analysis=data,adopted=False)
            record['attempts'].append(row)
            say(f'{key} · {n}/{attempts}차 수정 · {time.monotonic()-start:.1f}초 · '+compact(data))
            state=t.ready()
            record['model']={k:state.get(k) for k in ('engine','length')}
            if state.get('engine')=='llama':
                record['model']['name']='Qwen4-35B-A3B · llama.cpp'
            draft=deepcopy(book)
            parent=draft.get(v.id)
            plan=deepcopy(parent.plan)
            plan.authority=replace(plan.authority,parent=parent.plan.authority)
            # 기존 권한은 그대로 계승한다. 원본 테스트는 관찰 결과만 전달한다.
            trace=[]
            try:
                trial=draft.generate(repo,plan,state['length'],parent,model=generate,emit=say,trace=trace,
                                     feedback=compact(data))
            finally:
                row['calls']=[dict(path=r['path'],attempt=r['attempt'],located=r.get('located',False),
                    reason=r.get('code'),normalized=r.get('normalized',False),response_hash=digest(r.get('raw',''))) for r in trace]
            row.update(candidate=trial.label,hash=digest(trial.files),diff=digest(trial.ops))
            t.trials[key,n]=trial
            if trial.rejected or trial.plan.targets!=v.plan.targets:
                raise ValueError('정적 검증 또는 범위 검사 실패')
            if row['hash'] in seen:
                raise ValueError('동일 변경 반복')
            seen.add(row['hash'])
            candidate,_,guards=stage(base,trial,checked)
            change=compare(result,candidate)
            row.update(result=candidate,delta=change,flags=guards)
            say(explain(candidate)+' · '+compact(change))
            if (candidate['state']!='done' or guards or change['missing'] or change['skipped']
                    or change['regression'] or change['added'] or not failed(candidate)<failed(result)):
                record['reason']='개선 없음 또는 회귀 · 직전 버전 유지'
                break
            if not fresh() or deadline<time.monotonic() or cancel():
                raise ValueError('실행 조건 변경 또는 중단')
            proposal(repo,book,v)
            if book.get(v.id) is not v: raise ValueError('제안 버전 변경')
            # 채택할 때 원래 제안의 계획으로 위치와 권한을 다시 검증한다.
            restored=replace(v.plan,authority=replace(v.plan.authority,parent=v.plan.authority))
            accepted=book.publish(repo,restored,trial.ops,v)
            if accepted.rejected: raise ValueError('채택 시 정적 검증 실패')
            v=accepted
            result=candidate
            record.update(final=result,selected=v.label,seal=book.seals[v.label],delta=compare(before,result))
            row['adopted']=True
            say(v.show())
        record['verified']=passed(result) and not record['delta']['missing'] and before['state']=='done'
        if record['reason']=='미완료':
            record['reason']='기존 수집 테스트 통과' if record['verified'] else (
                '시도 한도 도달' if attempts and len(record['attempts'])==attempts else '검증 미완료 · '+result['message'])
    except KeyboardInterrupt:
        record['reason']='사용자 취소'
    except TimeoutError:
        record['reason']='실행 시간 초과'
    except (ValueError,RuntimeError,OSError) as exc:
        record['reason']=str(exc)[:150] if isinstance(exc,ValueError) else '모델 또는 실행기 오류'
    finally:
        record['elapsed']=round(time.monotonic()-start,3)
        try:
            unchanged=fresh()
        except (OSError,ValueError):
            unchanged=False
        if v and unchanged:
            try:
                proposal(repo,book,v)
                unchanged=book.get(v.id) is v
            except (KeyError,OSError,ValueError):
                unchanged=False
        if not unchanged:
            record.update(verified=False,reason='프로젝트 또는 환경 변경 · 만료')
        if v and 'final' in record:
            from .records import evidence
            record['proof']=evidence(record)
        say(key+' · '+record['reason']+f" · {record['elapsed']}초")
    return record


def valid(t,r):
    try:
        if r['project']!=t.repo.id or r['environment']!=environment() or snapshot(t.repo).hash!=r['snapshot']:
            return False
        if r['selected']:
            key=r['selected'].split()[0]
            v=t.proposals.get(key)
            proposal(t.repo,t.proposals,v)
            return v.label==r['selected'] and t.proposals.seals[v.label]==r['seal']
        return True
    except (OSError,ValueError,KeyError):
        return False
