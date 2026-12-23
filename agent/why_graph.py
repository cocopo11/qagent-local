"""색인이 해석한 정의와 원문을 연결한다. 코드를 불러오거나 실행하지 않는다."""
import ast
import builtins
import re
from .why_rules import tree_of
from .why_flow import first

LIMIT=24
DEPTH=4

def collect(view,task,path,start,end,names,add,links,question,level):
    files=set(view.tree())
    db=view.db
    roots=list(db.execute("""SELECT * FROM symbols WHERE path=? AND start<=? AND end>=?
        AND kind IN ('function','method','class') ORDER BY end-start""",(path,end,start)))
    roots=[r for r in roots if r['name'] in names]
    if not roots:return [],[],None
    pending=[(r,()) for r in roots[:LIMIT]]
    visited=set()
    required=[]
    missing=[]
    nodes={}
    routes={}
    sources={}
    cross=False
    def warn(text):
        if text not in missing and len(missing)<10:missing.append(text)
    while pending and len(visited)<LIMIT:
        task.check()
        sym,stack=pending.pop(0)
        sid,f=sym['id'],sym['path']
        if sid in stack:
            warn('순환 호출 · '+sym['qualified'])
            continue
        if sid in visited:continue
        if len(stack)>DEPTH or f not in files:
            warn('호출 깊이 또는 접근 범위 제한')
            continue
        visited.add(sid)
        src=view.body(f)
        if f not in sources:
            sources[f]=tree_of(src) if len(src)<=250000 else None
        tree=sources[f]
        node=next((x for x in ast.walk(tree) if isinstance(x,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef))
                   and x.name==sym['name'] and first(x)==sym['start'] and x.end_lineno==sym['end']),None) if tree else None
        if node is None:
            warn('정의 원문 미확인 · '+sym['qualified'])
            continue
        nodes[sid]=node
        known={a.asname or a.name for imp in tree.body if isinstance(imp,ast.ImportFrom) and
               not imp.level and imp.module=='collections' for a in imp.names if a.name in ('deque','Counter','defaultdict')}
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)):
            known.difference_update(a.arg for a in node.args.args)
        if sym['end']-sym['start']>=300 or len('\n'.join(src.splitlines()[sym['start']-1:sym['end']]))>12000:
            warn('긴 정의 생략 · '+sym['qualified'])
        else:
            if not stack and (sym['start']<start or sym['end']>end):
                warn('선택 범위 밖의 정의 · '+sym['qualified'])
            else:
                add('호출 정의' if stack else '선택 정의','fact',sym['qualified']+' · 정적 연결',sym['start'],sym['end'],
                file=f,src=src,symbol=sym['qualified'])
                required.append(next(i for i,x in enumerate(links) if x['path']==f and x['line']==sym['start'] and x['end']==sym['end']))
        edges=list(db.execute("""SELECT e.*,s.qualified AS caller FROM edges e JOIN symbols s ON s.id=e.owner
                   WHERE e.owner=? AND e.kind IN ('call','inherit','reference') ORDER BY e.kind='reference',e.line,e.col LIMIT 129""",(sid,)))
        if len(edges)>128:warn('참조 수 한도')
        for edge in edges[:128]:
            name=edge['name']
            dest=edge['target_id']
            if not dest:
                if edge['kind']=='call' and name not in known and name not in vars(builtins) and not name.endswith(('.add','.append','.popleft','.pop','.extend','.get')):
                    warn('미해결 호출 · '+name)
                continue
            other=db.execute('SELECT * FROM symbols WHERE id=?',(dest,)).fetchone()
            if not other or other['kind'] not in ('class','method','function'):continue
            if edge['kind']=='reference' and other['kind']!='class':continue
            for imp in tree.body:
                if (isinstance(imp,(ast.ImportFrom,ast.Import)) and any((a.asname or a.name)==name.split('.')[0] for a in imp.names)):
                    add('호출 연결','fact',name+' → '+other['qualified'],imp.lineno,imp.end_lineno,file=f,src=src)
                    required.append(next(i for i,x in enumerate(links) if x['path']==f and x['line']==imp.lineno and x['end']==imp.end_lineno))
            routes[sid,name]=dest
            cross=True
            pending.append((other,stack+(sid,)))
        for call in (x for x in ast.walk(node) if isinstance(x,ast.Call)):
            if not isinstance(call.func,(ast.Attribute,ast.Name)) or isinstance(call.func,ast.Attribute) and not isinstance(call.func.value,(ast.Name,ast.Attribute)):
                warn('미해결 동적 호출')
        if stack:
            for row in db.execute("SELECT path,line FROM edges WHERE target_id=? AND kind='call' LIMIT 4",(sid,)):
                if row['path'] in files:
                    add('호출 관계','fact','호출 후보 → '+sym['qualified'],row['line'],file=row['path'],src=view.body(row['path']))
    # 한 클래스 원문 안에 메서드가 전부 포함된 경우 참조를 재전송하지 않는다.
    required=[i for i in required if not any(links[j]['path']==links[i]['path'] and j!=i and
            links[j]['line']<=links[i]['line']<=links[i]['end']<=links[j]['end'] for j in required)]
    linked={}
    for (sid,_),dest in routes.items():linked.setdefault(sid,set()).add(dest)
    done=set()
    def cyclic(sid,trail):
        if sid in trail:return True
        if sid in done:return False
        done.add(sid)
        return any(cyclic(dest,trail|{sid}) for dest in linked.get(sid,()))
    if not any('순환' in m for m in missing) and any(cyclic(i,set()) for i in linked):warn('순환 호출')
    if pending or len(roots)>LIMIT:warn('정의 수 한도')
    for text in missing:add('누락된 근거','unknown',text+' · 실행 결과 확정 불가')
    result=None
    if cross and not missing and len(roots)==1:
        result=trace_set(nodes,routes,roots[0]['id'],sources,question,level,add,required)
    if not cross and not missing and len(roots)==1 and roots[0]['id'] in nodes:
        from .why_sequence import accumulation
        result=accumulation(nodes[roots[0]['id']],question,add)
    if cross and not missing and result is None and required:
        for (sid,label),child in list(routes.items())[:4]:
            if sid in nodes and child in nodes and nodes[sid].name!=nodes[child].name:
                add('변경 영향','inferred',f'{nodes[sid].name}에서 연결된 {label}의 인자나 반환 계약이 바뀌면 호출 방식과 예외 처리도 함께 검토하세요.',
                    extra=required[:8],symbol=nodes[sid].name)
    return list(dict.fromkeys(required)) if cross else [],missing,result


def trace_set(nodes,routes,root,sources,q,level,add,refs):
    """한정된 집합 누적 패턴의 AST만 인정한다. 자유 표현식은 계산하지 않는다."""
    def match(fn,template,names):
        if (type(fn)!=ast.FunctionDef or fn.decorator_list or fn.args.defaults or fn.args.vararg
            or fn.args.kwarg or fn.args.kwonlyargs or fn.args.posonlyargs or len(fn.args.args)!=len(names)):return False
        body=fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
        return ast.dump(ast.Module(body=body,type_ignores=[]))==ast.dump(ast.parse(template))
    try:
        fn=nodes[root]
        if not isinstance(fn,ast.FunctionDef):return
        body=fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
        store=body[0].targets[0].id
        gen=body[1].value.args[0]
        var=gen.generators[0].target.id
        inp=fn.args.args[0].arg
        call=gen.elt.func.id
        child=routes[root,call]
        second=nodes[child]
        db,key=[a.arg for a in second.args.args]
        final=second.body[-1].value.func.id
        leaf=nodes[routes[child,final]]
        dst,item=[a.arg for a in leaf.args.args]
        if len({store,inp,call,var,'sum','set'})!=6 or final in (db,key):return
        for t in sources.values():
            if any(not isinstance(n,(ast.FunctionDef,ast.ImportFrom,ast.Import)) for n in t.body):return
            bound=[n.name for n in t.body if isinstance(n,ast.FunctionDef)]
            bound.extend(a.asname or a.name for n in t.body if isinstance(n,(ast.ImportFrom,ast.Import)) for a in n.names)
            if {'sum','set','*'}&set(bound) or len(set(bound))!=len(bound):return
        if not match(fn,f'{store}=set()\nreturn sum({call}({store},{var}) for {var} in {inp})',[inp]):return
        if not match(second,f'if {key} is None: return False\nreturn {final}({db},{key})',[db,key]):return
        dedup=None
        for allow in ('True','False'):
            if match(leaf,f'if {item} in {dst}: return {allow}\n{dst}.add({item})\nreturn True',[dst,item]):dedup=allow=='False'
        if dedup is None:return
    except (IndexError,KeyError,AttributeError,ValueError,SyntaxError):
        return
    def note(topic,text,kind='inferred'):add(topic,kind,text,extra=refs,symbol=fn.name)
    note('호출 흐름',f'{fn.name} → {second.name} → {leaf.name} · 호출마다 빈 집합을 만듭니다. None은 거절하고 빈 문자열은 키로 받습니다. '+('첫 등록만 셉니다.' if dedup else '중복도 셉니다.'),'fact')
    note('변경 영향','중복 분기의 반환값을 바꾸면 None이 아닌 중복 횟수만큼 합계가 달라집니다. 다른 호출의 키는 남지 않습니다.')
    note('복잡도','해시·동등 비교 비용이 일정하면 평균 시간 O(n), 추가 공간 O(고유 키 수)입니다. 해시 충돌이 가능하며 해시 가능성과 불변성은 다릅니다.')
    note('대안','리스트와 append를 쓰면 중복 탐색은 선형입니다. 서로 다른 키 n개라면 0부터 n−1까지 총 n(n−1)/2회 비교합니다. 5개는 10회입니다.')
    if level=='advanced':note('경계 조건','해시 불가능한 키는 TypeError를 낼 수 있습니다. 공유 집합으로 바꾸면 검사와 추가 사이를 별도로 동기화해야 합니다.')
    if dedup and re.search('기존.*성공',ast.get_docstring(leaf) or ''):note('계약 대조','기존 키도 성공한다는 문서와 달리 중복 분기는 False를 반환합니다.')
    m=re.search(r'(?<![\w.])'+re.escape(fn.name)+r'\(\s*(\[[^\]\n]{0,240}\])\s*\)',q)
    if not m:return
    try:arg=ast.parse(m[1],mode='eval').body
    except (SyntaxError,ValueError,RecursionError):return
    if type(arg)!=ast.List or len(arg.elts)>16 or any(type(x)!=ast.Constant or type(x.value) not in (int,str,bool,type(None)) for x in arg.elts):return
    values=[x.value for x in arg.elts]
    seen=set()
    trace=[]
    total=0
    for v in values:
        new=v not in seen
        if v is not None:
            total+=int(new or not dedup)
            seen.add(v)
        trace.append(f'{v!r} → '+('거절' if v is None else '등록' if new else '중복')+f' (합계 {total})')
    note('입력 추적',f'{fn.name} 정적 계산 결과 {total} · '+' / '.join(trace)+' · 표시된 구현과 내장 set, sum 기준입니다.')
    return total


def warnings(text,r):
    issues=[]
    tests=[(r'해시\s*충돌(?:이|은)?\s*(?:없|없이|발생하지 않)','해시 충돌은 가능합니다.'),
           (r'해시 가능[^.\n]{0,15}(?:불변|immutable)|불변[^.\n]{0,10}해시 가능','해시 가능성과 불변성은 같은 조건이 아닙니다.'),
           (r'(?:실제|저자|작성자).{0,20}(?:장애를 겪|때문에 구현|의도한 것이 확실)','기록 밖의 작성 동기는 확인할 수 없습니다.')]
    tracked=any(i['topic']=='호출 흐름' for i in r['items'])
    if tracked:
        tests.extend([(r'영속\s*(?:상태|저장)|데이터베이스(?:를|에)?\s*(?:사용|저장)|전역으로 저장|잠금이 존재','호출별 지역 집합입니다. 영속 저장소나 동기화 구현은 확인되지 않습니다.'),
                      (r'빈 문자열.{0,15}(?:None과 같|거절|거부)','빈 문자열과 None은 서로 다릅니다.')])
    claims=[]
    for sentence in re.split(r'[.\n;]+',text):
        if re.search(r'가정|전제|라면|다면|여부|미확인|알 수 없|확인할 수 없|지 않|아니|다른 개념|다릅|다르|구별|구분|불확실',sentence):
            continue
        for pattern,note in tests:
            if re.search(pattern,sentence,re.I) and note not in issues:
                issues.append(note)
        if tracked and '리스트' in sentence and '비교' in sentence:
            size=re.search(r'(?:서로 다른|고유).{0,12}?(\d{1,6})개',sentence)
            count=re.search(r'(?<!\d)(\d{1,12})\s*(?:회|번)',sentence)
            if count and (size or ('개' not in sentence and re.search(r'리스트\s*비교',sentence))):
                n=int(size[1]) if size else 5
                expected=n*(n-1)//2
                if int(count[1])!=expected:
                    issues.append(f'고유 키 {n}개를 빈 리스트부터 순차 검사하면 {expected}회 비교합니다.')
        for part in sentence.split(','):
            if re.search(r'중간|번째|단계|직후|처음|예시|예를 들어',part) and not re.search('최종|마지막',part):
                continue
            claims.extend(re.findall(r'(?:결과|정답|합계)(?:은|는|가)?\s*[:=]?\s*\**(-?\d+)',part))
    if len(set(claims))>1 or any(len(x)>12 for x in claims) or (r.get('calculated') is not None and any(int(x)!=r['calculated'] for x in claims)):
        issues.append('수치가 서로 다릅니다. 제목과 본문을 정적 계산과 대조하세요.')
    if r.get('missing'):issues.append('필요한 구현을 확인하지 못해 결과를 확정할 수 없습니다.')
    return issues
