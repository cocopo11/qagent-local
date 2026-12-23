"""읽기 전용 설명. 위치와 후속 질문은 같은 세션의 같은 원문에만 연결한다."""
from hashlib import sha256
import re
import secrets
import ast

import json
from agent.repository.graph import references
from agent.repository.explorer import SECRET, classify
from .why_flow import Flow,first,DEFS
from .why_rules import LEVELS,FOCUS,tree_of,enclosing,analyze


def require(value,message):
    if not value:
        raise ValueError(message)


def digest(text):
    return sha256(text.encode()).hexdigest()


def source(s,p):
    from agent.repository.git import git_info
    from agent.terminal.tools import own,protected
    area=p.get('git')
    issue=None
    v=None
    require(not p.get('files') or len(p['files'])==1,'설명 대상은 한 파일씩 선택하세요.')
    path=p.get('path') or next(iter(p.get('files',[])),'')
    if p.get('finding'):
        issue=s.reviews.get(p['finding'])
        require(issue and s.link_stamp()==p.get('stamp'),'리뷰 근거 만료')
        path=issue['proof']['path']
        ver=issue['proof']['version']
        area={'HEAD':'staged','INDEX':'staged'}.get(ver)
    if p.get('id'):
        v=s.version(p)
        require(not issue and not area and v.plan.stamp==s.session.stamp,'제안 기준 만료')
        if not path and len(v.files)==1:
            path=next(iter(v.files))
        require(path in v.files,'제안 파일을 선택하세요.')
        before=v.original[path]
        old='WORKTREE'
        if p.get('previous'):
            require(v.number>1,'이전 버전 없음')
            prev=s.proposals.get(v.id,v.number-1)
            before=prev.files.get(path,'')
            old=prev.label
        return path,old,before,v.label,v.files[path],v,None
    if area:
        require(area in ('staged','unstaged'),'Git 영역 확인')
        snaps={'protected':protected if own(s.repo) else None}
        data=git_info(s.repo,True,selection='all',limit=s.repo.limits.max_files*3,snapshots=snaps)
        for row in data['diff']:
            if row['path']!=path or row.get('old_path'):
                continue
            left,right=snaps[row['area'],path]
            if issue:
                if ver in (row['before'],row['after']):
                    return path,'','',ver,left if ver==row['before'] else right,None,issue
            elif area==row['area']:
                return path,row['before'],left,row['after'],right,None,None
        raise ValueError('선택한 Git 변경이 없거나 경로 변경입니다.')
    files,_=s.targets(dict(files=[path]))
    return files[0],'','','WORKTREE',s.repo.body(path),None,issue


def build(s,task,p,*,snapshot=False,comparison=None):
    # A snapshot has no Git, proposal, test execution, provider or mutation services.
    if snapshot:
        from contextlib import nullcontext as allowed
        def guard(text):
            require(not SECRET.search(text),'민감한 내용 차단')
            return text.replace('<|','< |').replace('|>','| >')
        def protected_test(path):
            return classify(path,'')[1]
    else:
        from agent.repository.git import git_info, changesets
        from agent.terminal.tools import allowed,guard
        from agent.verification.session import valid,protected_test
    level=p.get('level','developer')
    focus=p.get('focus','why')
    require(level in LEVELS and focus in FOCUS,'설명 수준 또는 관점 오류')
    question=guard(p.get('text','')).strip()
    require(len(question)<=2000,'설명 질문은 최대 2000자입니다.')
    if snapshot:
        path=p['path']
        old,left,version,right,v,issue='','','WORKTREE',s.repo.body(path),None,None
    else:
        path,old,left,version,right,v,issue=source(s,p)
    guard(left)
    guard(right)
    if comparison is not None:
        require(snapshot,'비교 원문은 읽기 전용 분석에만 사용합니다.')
        old,left,version,right,hunks=comparison
        guard(left)
        guard(right)
    else:
        hunks=changesets(left,right) if old else []
    idx=p.get('hunk',0)
    if old:
        require(type(idx) is int and 0<=idx<len(hunks),'변경 구간 번호 확인')
        h=hunks[idx]
        side='new' if h['new_start'] else 'old'
        start,end=h[side+'_start'],h[side+'_end']
    body,ver=(left,old) if old and not h['new_start'] else (right,version)
    lines=body.splitlines()
    tree=tree_of(body) if (path.lower() if snapshot else path).endswith('.py') else None
    if not old:
        start,end=p.get('range') or [1,len(lines)]
        cursor=issue['proof']['line'] if issue else p.get('cursor')
        if cursor is not None:
            require(type(cursor) is int and 1<=cursor<=len(lines),'커서 위치 확인')
            if issue:
                require(lines[cursor-1].strip()==issue['code'].strip(),'리뷰 원문 불일치')
            node=enclosing(tree,cursor) if tree else None
            start,end=(first(node),node.end_lineno) if node else (cursor,cursor)
    require(type(start)==type(end)==int and 1<=start<=end<=len(lines),'파일과 행 범위를 확인하세요.')
    model=Flow(tree) if tree else None
    sides={ver:model}
    if old and path.endswith('.py'):
        other=old if ver==version else version
        other_tree=tree_of(left if other==old else right)
        sides[other]=Flow(other_tree) if other_tree else None
    items=[]
    links=[]
    bodies={}
    spans={}
    if tree:
        for n in ast.walk(tree):
            if isinstance(n,(ast.Return,ast.Call,ast.BinOp,ast.Assign,ast.AugAssign,ast.AnnAssign,ast.If,ast.While)):
                last=n.body[0].lineno-1 if isinstance(n,(ast.If,ast.While)) else n.end_lineno
                spans[n.lineno]=max(spans.get(n.lineno,n.lineno),last)

    def add(topic,kind,text,line=None,last=None,*,file=path,rev=ver,src=body,extra=None,support=(),symbol=None):
        refs=[]
        for pos in dict.fromkeys([line,*support] if line else []):
            key=file,rev
            if key not in bodies:
                bodies[key]=(src,digest(src),src.splitlines())
            _,fingerprint,rows=bodies[key]
            stop=last if pos==line and last else spans.get(pos,pos) if file==path and rev==ver else pos
            require(1<=pos<=stop<=len(rows),'원문 범위 불일치')
            excerpt='\n'.join(rows[pos-1:stop])
            link=dict(path=file,version=rev,line=pos,end=stop,excerpt=guard(excerpt),hash=fingerprint,
                      revision=s.link_stamp(),project=s.project)
            if link not in links:
                links.append(link)
            refs.append(links.index(link))
        if extra:
            refs.extend(extra)
        scope=sides.get(rev) if file==path else None
        if scope and not symbol:
            d=scope.at(line or start)
            symbol=scope.symbol(d)
        items.append(dict(symbol=symbol or '<module>',topic=topic,kind=kind,text=guard(text)[:600],refs=refs,semantic='미검증'))
    if old:
        for prefix,source_text,rev in [('old',left,old),('new',right,version)]:
            if h[prefix+'_start']:
                add('변경 전' if prefix=='old' else '변경 후','fact',rev+' · '+h[prefix+'_code'][:220],
                    h[prefix+'_start'],h[prefix+'_end'],src=source_text,rev=rev)
        diff_refs=list(range(len(links)))
        if v:
            add('요구사항','stated',v.label+' 요청 · '+v.plan.request,extra=diff_refs)
            operations=[o for o in v.ops if o['path']==path]
            relevant=[o for o in operations if old=='WORKTREE' and h['old_start'] and
                      o['begin'][0]<=h['old_end'] and o['finish'][0]>=h['old_start']]
            reasons=list(dict.fromkeys(o['reason'] for o in relevant or operations))
            add('제안 이유','stated',('이 구간의 제안 이유 · ' if relevant else '이 버전에 기록된 파일 단위 이유 · ')+' / '.join(reasons),extra=diff_refs)
            if v.plan.tests:
                add('관련 테스트','inferred','계획의 확인 후보 · '+', '.join(v.plan.tests[:4]),extra=diff_refs)
        add('변경 영향','inferred','변경하지 않으면 기존 구간의 동작이 남습니다. 같은 입력에 대한 반환값과 예외, 호출부의 기대값을 두 버전에서 비교하세요.',extra=diff_refs)
        add('대안','inferred','기존 계약을 유지해야 한다면 별도 함수로 분리해 호출부부터 옮길 수 있습니다. 두 경로의 회귀 검사가 필요합니다.',extra=diff_refs)
    if issue:
        add('리뷰 후보','inferred',issue['summary']+' · '+issue['condition']+' · '+issue['impact'],issue['proof']['line'])
    task.check()
    names=analyze(tree,lines,start,end,level,add,model)
    if old:
        changes=[x for x in items if x['topic']=='실행 예시']
        for example in changes:
            add('변경 영향','inferred','변경 구간의 대입 결과 · '+example['text']+' 이전 식과 비교해 호출자의 기대값을 확인하세요.',extra=diff_refs)
        if v and not v.plan.tests:
            add('관련 테스트','inferred','정상 입력과 경계 입력에 대해 기존 계약을 고정한 회귀 테스트로 두 버전을 비교하세요.',extra=diff_refs)
    if not any(x['path']==path and x['version']==ver and start<=x['line']<=end for x in links):
        add('원문','fact','선택 구간에 분석 가능한 정의나 제어문이 없습니다.',start,end)
    required,missing,calculated=[],[],None
    if ver=='WORKTREE' and not old and names:
        with allowed(s.repo) as view:
            from .why_graph import collect
            required,missing,calculated=collect(view,task,path,start,end,names,add,links,question,level)
            for fn in [x for x in model.defs if x.name in names and first(x)<=end and start<=x.end_lineno][:16]:
                rows=list(view.db.execute("SELECT id,qualified FROM symbols WHERE path=? AND name=? AND start IN (?,?) AND kind IN ('function','method','class')",
                                          (path,fn.name,first(fn),fn.lineno)))
                if len(rows)!=1:continue
                sid,qualified=rows[0]
                for row in references(view.db,sid,'call',6):
                    f=row['path']
                    if row['target_id']!=sid or f not in view.tree() or not row['line']:continue
                    test=protected_test(f)
                    add('관련 테스트' if test else '호출 관계','fact',
                        ('테스트 호출 후보 · 통과 여부 별도 확인' if test else '호출 후보 · '+str(row['caller']))+' → '+qualified,
                        row['line'],file=f,src=view.body(f),symbol=model.symbol(fn))
            related_names=set(names)|{i['symbol'].rsplit('.',1)[-1] for i in items if i['topic']=='호출 정의'}
            for f in [x for x in view.tree() if x.lower().endswith(('.md','.rst'))][:12]:
                task.check()
                doc=view.body(f)
                for i,line in enumerate(doc.splitlines(),1):
                    if any(re.search(r'(?<!\w)'+re.escape(n)+r'(?!\w)',line) for n in related_names):
                        add('문서','stated','이름 언급 · 계약 미확인 · '+line[:220],i,file=f,src=doc)
                        break
        for c in ([] if snapshot else git_info(s.repo,path=path,limit=2,soft=True).get('commits',[])):
            add('Git 기록','stated','파일 이력 · '+c['commit']+' · '+c['subject'])
    if not snapshot and (v or ver=='WORKTREE'):
        for run in reversed(list(s.runs.values())):
            if run['selected']==(v.label if v else '') and valid(s,run):
                from agent.ide.service import test_status
                result=run.get('final') if v else run.get('baseline')
                add('검사 기록','fact',f"{run['id']} · {run['selected'] or 'WORKTREE'} · {test_status(result)} · 수집된 검사 범위에 한정")
                break
    # 직접적인 함수 본문만 계약 비교에 사용한다. 중첩 정의·분기·재할당은 제외한다.
    for fn in model.defs if model else ():
        if not isinstance(fn,(ast.FunctionDef,ast.AsyncFunctionDef)) or len(fn.body)!=2:continue
        doc=ast.get_docstring(fn)
        ret=fn.body[-1]
        if not doc or not isinstance(ret,ast.Return) or not start<=ret.lineno<=end:continue
        stated=re.fullmatch(r'정수에\s*(\d{1,6})[을를]?\s*(더한|뺀)\s*값을\s*반환한다[.]?',doc.strip())
        expr=ret.value
        args=[x.arg for x in fn.args.posonlyargs+fn.args.args]
        if not (stated and isinstance(expr,ast.BinOp) and isinstance(expr.left,ast.Name) and
                expr.left.id in args and isinstance(expr.op,(ast.Add,ast.Sub)) and
                isinstance(expr.right,ast.Constant) and type(expr.right.value) is int and abs(expr.right.value)<100000):
            continue
        expected=int(stated[1])*(1 if stated[2]=='더한' else -1)
        actual=expr.right.value*(1 if isinstance(expr.op,ast.Add) else -1)
        note=f'{model.symbol(fn)} · {expr.left.id}=4를 대입하면 문서상 {4+expected}, 반환식은 {4+actual}입니다. '
        note+='이 예시에서 값이 일치합니다.' if actual==expected else '기록과 식이 다릅니다. 호출자의 기대값을 확인하세요.'
        add('계약 대조','inferred',note,ret.lineno,support=[fn.body[0].lineno])
    if not any(i['topic']=='복잡도' for i in items) or focus=='cost':
        add('복잡도','unknown','전체 시간·공간 상한은 입력 크기와 호출 비용, 반복 횟수가 확정되지 않아 판정하지 않았습니다.')
    add('확인할 점','unknown','기록 밖의 작성 의도와 AI 작성 여부는 확인할 수 없습니다. 원문 위치가 일치해도 의미는 별도 검토가 필요합니다.')
    if calculated is not None:
        for row in list(items):
            if row['topic']=='문서' and re.search('중복.*(?:성공|허용|True)',row['text']) and any('첫 등록만' in i['text'] for i in items):
                add('계약 대조','inferred','문서의 중복 허용 표현과 현재 중복 거절 분기가 다릅니다. 적용 범위를 확인하세요.',extra=row['refs']+required)
    if focus=='why':
        for pattern,f in [('복잡|시간|공간','cost'),('대안|비교|다른 방법','alternatives'),('영향|제거','impact'),('테스트','tests'),('호출','calls'),('예시|쉽게|결과|반환값|입력|계산|누적 과정','easy')]:
            if re.search(pattern,question):
                focus=f
                break
    priority={'cost':['복잡도'],'alternatives':['대안'],'impact':['변경 영향','경계 조건'],'tests':['관련 테스트','검사 기록','계약 대조'],
              'calls':['호출 관계','호출'],'easy':['실행 예시','쉽게 보기'],'why':['제안 이유','파일 요약','계약 대조','선택 이유','역할','흐름','설계','경계 조건']}[focus]
    if question and focus=='easy' and calculated is None and not any(i['topic'] in ('실행 예시','입력 추적') for i in items):
        priority=['계산 한계']+priority
        add('계산 한계','unknown','이 경로의 결과를 정적으로 확정할 수 없습니다. 호출과 예외 조건은 별도로 확인하세요.' if snapshot else '이 경로의 결과를 정적으로 확정할 수 없습니다. 호출과 예외 조건은 모델 상세 요청에서 별도로 확인하세요.')
    if focus in ('tests' ,'calls','alternatives','impact') and not any(i['topic'] in priority for i in items):
        add(priority[0],'unknown','이 범위에서는 관련 근거를 찾지 못했습니다.')
    if focus=='why' and re.search('작성자.*의도|의도|누가|실제 목적',question):
        priority=['명시된 설명','주석','확인할 점']+priority
        next(i for i in items if i['topic']=='확인할 점')['text']+=(' 관련 설계 문서가 있다면 직접 대조하세요.' if snapshot else ' 관련 설계 문서가 있다면 모델 상세 요청에서 대조하세요.')
    elif focus=='why' and re.search('재할당|대입|변수|저장',question):
        priority=['데이터 변화','실행 예시']+priority
    elif focus=='why' and re.search('분기|조건|예외|조기 반환',question):
        priority=['경계 조건','흐름']+priority
    elif question and calculated is None and focus=='why' and not re.search('구현|왜|이유|설명|근거|동작|역할|큐|스택|방문|캐시|조건|코드',question):
        add('오프라인 한계','unknown','이 질문은 현재 정적 규칙으로 답하기 어렵습니다.'+('' if snapshot else ' 원하는 경우 모델 상세 요청을 선택하세요.'))
        priority=['오프라인 한계']+priority
    if level=='beginner' and focus in ('why','easy'):
        priority=['실행 예시','쉽게 보기']+priority
    if level=='advanced' and focus=='why':
        priority=['복잡도','대안']+priority
        if not any(i['topic']=='복잡도' and i['kind']=='inferred' for i in items):
            priority=priority[1:]
    if missing and (focus=='why' and priority[0]!='오프라인 한계' or re.search('실행|결과',question)):priority=['누락된 근거']+priority
    elif any(i['topic']=='입력 추적' for i in items) and focus in ('why','easy'):priority=['입력 추적']+priority
    elif any(i['topic']=='누적 규칙' for i in items) and focus=='why':priority=['누적 규칙','선택 이유']+priority
    elif required and focus=='why':priority=['호출 흐름','계약 대조','호출 정의']+priority
    items.sort(key=lambda i:priority.index(i['topic']) if i['topic'] in priority else len(priority))
    if level=='brief':
        items=[i for i in items if i['topic']=='누락된 근거']+[i for i in items if i['topic']!='누락된 근거'][:3]
    quiz=[]
    if p.get('quiz') or level=='interview':
        for i in items:
            if i['kind']=='unknown' or not i['refs']:
                continue
            q={'입력 추적':'질문의 입력에서 어떤 상태 변화로 합계가 결정되나요?', '대안':'다른 방식과 비교하면 무엇을 잃거나 얻나요?', '복잡도':'어떤 전제에서 이 비용이 성립하나요?',
               '선택 이유':'이 구조를 택할 기술적 이유는 무엇일까요?', '경계 조건':'경계 입력에서 무엇을 확인해야 하나요?',
               '변경 영향':'이 변경을 하지 않으면 어떤 점이 달라지나요?', '실행 예시':'함수 입력이 4일 때 어떤 경로로 무엇을 반환하나요?',
               '흐름':'이 지점이 실행 흐름에서 하는 일은 무엇인가요?', '제안 이유':'제안에 명시된 수정 목적은 무엇인가요?'}.get(i['topic'])
            if q and not any(x['question'].endswith(q) for x in quiz):
                ev=links[i['refs'][0]]
                quiz.append(dict(question=f"{i['symbol']} · L{ev['line']} · "+q,answer=i['text'],refs=i['refs']))
            if len(quiz)==3:
                break
        if not quiz:
            observed=next((i for i in items if i['kind']=='fact' and i['refs']),None)
            if observed:
                quiz.append(dict(question=path+'에서 직접 확인할 수 있는 사실은 무엇인가요?',answer=observed['text'],refs=observed['refs']))
    target=dict(path=path,version=ver,start=start,end=end,base=old,after=version,hunk=idx,hunks=len(hunks),
                project=s.project,stamp=s.link_stamp(),hash=digest(body))
    # 질문에 따라 앞부분만 고르는 대신 원문을 함수 및 문장 경계로 분리해 둔다.
    if tree:
        for node in ast.walk(tree):
            if len(links)>=400:break
            if not isinstance(node,(ast.stmt,ast.Call)) or not start<=node.lineno<=node.end_lineno<=end:continue
            literal='\n'.join(lines[node.lineno-1:node.end_lineno])
            if len(literal)>4096:continue
            add('원문','fact','',node.lineno,node.end_lineno)
            items.pop()
    token=digest(json.dumps([target,links,digest(left),digest(right),[i for i in items if i['topic']=='Git 기록']],ensure_ascii=False,separators=(',',':')))
    return dict(target=target,required=required,missing=missing,calculated=calculated,items=items,links=links,quiz=quiz,level=LEVELS[level],focus=FOCUS[focus],
                text=f'{path} · {ver} L{start}–{end}\n'+items[0]['text'],revision=token),bodies


def explain(s,task,op,params):
    from agent.terminal.tools import guard
    p=dict(params)
    require(p.get('expected',s.link_stamp())==s.link_stamp(),'근거 만료')
    key=p.get('follow')
    if key:
        saved=s.explanations.get(key)
        require(saved,'설명 세션 만료')
        p={**saved[0],**{k:p[k] for k in ('level','focus','text','quiz') if k in p}}
    task.progress('설명 대상과 근거 버전 대조 중')
    r,bodies=build(s,task,p)
    if key:
        require(saved[1]==r['revision'],'근거 만료 · 다시 설명을 요청하세요.')
    if op=='whyLocate':
        i=params.get('index')
        require(key and type(i) is int and 0<=i<len(r['links']),'근거 만료')
        link=r['links'][i]
        return dict(link=link,body=bodies[link['path'],link['version']][0])
    if params.get('detail') is True:
        from .why_context import detailed,length_check
        state=s.ready()
        msg,limit=detailed(r,p.get('text',''),state)
        from .why_graph import warnings
        b=r['budget']
        task.progress(f"근거 {len(b['files'])}개 파일 · 입력 {b['cost']} {b['unit']} / 문맥 {b['context']} · 출력 설정 {b['configured']} / 요청 {limit}")
        task.preview_budget=r['budget']
        try:
            text,stats=s.models.generate(task,s.instance,msg,limit,state.get('timeout',240))
        finally:
            task.preview_budget=None
        require(stats.get('stop') not in ('limit','length','cancel','timeout') and not stats.get('truncated') and text.strip(),'출력 잘림 · 설명 미완료')
        r['supplement']=dict(kind='inferred',text=guard(text),warnings=warnings(text,r),semantic='미검증',simulated=bool(state.get('fixture')))
        check=length_check(p.get('text',''),text)
        if check:
            r['supplement']['length']=check
            if not check['matched']:
                unit=check['unit']
                mode={'min':'이상','max':'이내','exact':'정확히'}[check['mode']]
                r['supplement']['warnings'].append(
                    f"설명 길이 불일치 · 요청 {check['requested']}{unit} {mode} · 응답 추정 {check['actual']}{unit}")
    s.refresh(task)
    require(r['target']['stamp']==s.link_stamp(),'설명 중 원문 변경')
    handle=secrets.token_hex(16)
    if len(s.explanations)>=24:
        s.explanations.pop(next(iter(s.explanations)))
    s.explanations[handle]=(p,r['revision'])
    r['follow']=handle
    return r
