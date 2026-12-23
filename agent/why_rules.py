"""Python 정적 관찰과 조건부 설명. 분석 대상은 실행하지 않는다."""
import ast
from .why_flow import DEFS,Flow,comments,first,name,uses

LEVELS={'brief':'짧은 설명','beginner':'입문자','developer':'일반 개발자','advanced':'심화','interview':'기술 면접 준비'}
FOCUS={'why':'선택 이유','easy':'쉽게 설명','alternatives':'대안','impact':'변경 영향',
       'cost':'복잡도','calls':'관련 코드','tests':'관련 테스트'}


def tree_of(body):
    if len(body)>250000:
        raise ValueError('정적 분석 파일 한도 초과')
    try:
        return ast.parse(body)
    except (SyntaxError,ValueError,RecursionError):
        return None


def enclosing(tree,line):
    choices=[x for x in ast.walk(tree) if isinstance(x,DEFS) and
             min([d.lineno for d in x.decorator_list]+[x.lineno])<=line<=x.end_lineno]
    return min(choices,key=lambda x:x.end_lineno-x.lineno,default=None)


def analyze(tree,lines,start,end,level,add,model):
    if tree is None:
        add('한계','unknown','Python 구문 구조를 확인하지 못했습니다.')
        return []
    nodes=sorted([n for n in ast.walk(tree) if start<=getattr(n,'lineno',0)<=end],key=lambda n:n.lineno)
    defs=[x for x in nodes if isinstance(x,DEFS)]
    owner=enclosing(tree,start)
    if owner and owner not in defs:defs.insert(0,owner)
    names=[d.name for d in defs]
    if len(defs)>1:
        add('파일 요약','fact',f'이 범위에 함수·클래스 정의 {len(defs)}개가 연결됩니다. 각 정의의 계약을 따로 읽습니다.')
    for d in defs[:16]:
        cls=isinstance(d,ast.ClassDef)
        methods=[x.name for x in d.body if isinstance(x,DEFS)]
        args='' if cls else ast.unparse(d.args)[:140]
        ret='' if cls or not d.returns else ' → '+ast.unparse(d.returns)[:60]
        direct=[s for s in d.body if isinstance(s,ast.Return)]
        result=''
        if len(direct)==1 and direct[0].value and start<=direct[0].lineno<=end:
            result=' · 본문 반환식 '+ast.unparse(direct[0].value)[:100]
        add('역할','fact',('클래스 '+d.name+' · 내부 정의 '+', '.join(methods[:8]) if cls else
            f'함수 {d.name}({args}){ret}{result}'),d.lineno,support=[direct[0].lineno] if result else [])
        if cls and methods:
            add('설계','inferred','관련 동작을 한 타입에 모으면 상태를 공유하기 쉽습니다. 공유 상태가 없다면 독립 함수가 결합을 줄일 수 있습니다.',d.lineno)
        if d.body and isinstance(d.body[0],ast.Expr) and ast.get_docstring(d):
            doc=d.body[0]
            if doc.end_lineno<=end or d is owner:
                add('명시된 설명','stated',ast.get_docstring(d)[:300],doc.lineno,doc.end_lineno)
        for dec in d.decorator_list:
            if model.decorators.get(dec) in ('functools.lru_cache','functools.cache'):
                add('선택 이유','inferred',f'{d.name}에서 같은 인자의 결과를 재사용할 수 있습니다. 순수 계산에는 유리하지만 외부 상태가 바뀌면 오래된 결과가 남을 수 있습니다.',dec.lineno)
                add('대안','inferred','매번 계산하면 캐시 공간과 무효화 관리가 필요 없지만 반복 계산이 늘어납니다.',dec.lineno)
    for i,text in comments(lines):
        if start<=i<=end:
            add('주석','stated',text[:180],i)
    types={ast.If:'조건에 따라 실행 경로를 나눕니다',ast.For:'항목을 순회합니다',ast.While:'조건이 참인 동안 반복합니다',
           ast.Return:'현재 호출의 반환 지점',ast.Raise:'예외 발생 지점',ast.ExceptHandler:'예외 처리 분기',
           ast.Await:'비동기 결과를 기다립니다',ast.AsyncFor:'비동기 항목을 순회합니다',ast.Yield:'값을 하나씩 제공합니다',
           ast.Import:'의존 모듈',ast.ImportFrom:'의존 모듈',ast.Match:'패턴별 분기'}
    flow=[n for n in nodes if type(n) in types]
    for n in flow[:32]:
        cond=[]
        if isinstance(n,ast.Return):
            child=n
            for parent in model.ancestors(n):
                if isinstance(parent,DEFS):break
                if isinstance(parent,ast.If):
                    cond.append(ast.unparse(parent.test)[:80]+(' 참' if child in parent.body else ' 거짓'))
                child=parent
        add('흐름','fact',types[type(n)]+' · '+lines[n.lineno-1].strip()[:130]+(' · '+' 및 '.join(cond) if cond else ''),n.lineno)
    for n in [x for x in nodes if isinstance(x,(ast.AugAssign,ast.Assign,ast.AnnAssign))][:6]:
        add('데이터 변화','fact','대입 · '+ast.unparse(n)[:160],n.lineno)
    calls=[n for n in nodes if isinstance(n,ast.Call)]
    fn={n:ast.unparse(n.func)[:100] for n in calls[:100]}
    for n in list(fn)[:4]:
        add('호출','fact',fn[n]+' 호출식이 있습니다. 실제 호출 여부는 경로에 따라 달라집니다.',n.lineno)
    def rule(node,why,alternative,impact,cost='',support=()):
        for topic,text in [('선택 이유',why),('대안',alternative),('변경 영향',impact),('복잡도',cost)]:
            if text:
                add(topic,'inferred',text,node.lineno,support=support)
    for x in calls[:300]:
        if not isinstance(x.func,ast.Attribute):continue
        attr=x.func.attr
        typ=model.types.get(x)
        if attr not in ('pop','popleft') or x.args or x.keywords:continue
        source=ast.unparse(x.func.value)[:60]
        evidence=model.traversal(x)
        if typ=='set' and attr=='pop':
            rule(x,f'{source}는 집합입니다. pop은 임의의 원소 하나를 제거해 반환하며 순서에 의존할 수 없습니다.',
                 '꺼내는 순서가 필요하면 순서가 정의된 컨테이너를 선택하세요.',
                 '빈 집합이면 KeyError가 발생합니다.',support=[model.origins[x]])
        elif typ=='deque' and attr=='popleft':
            if evidence:
                rule(x,f'{source}의 왼쪽에서 꺼내고 같은 큐 오른쪽에 후속 항목을 넣습니다. 이웃을 넣고 방문을 관리하면 BFS 순서에 적합합니다.',
                     '오른쪽에서 꺼내면 최근 항목이 먼저 나와 최단 거리 순서를 잃을 수 있습니다.',
                     '순환 그래프에서 방문 처리를 제거하면 같은 정점을 다시 처리할 수 있습니다.',
                     '표준 deque 양 끝은 O(1)입니다. 정점 V개를 한 번씩 넣고 간선 E개를 한 번씩 보는 인접 리스트라면 시간 O(V+E), 보조 공간 O(V)입니다.',
                     [model.origins[x],*evidence])
            else:
                add('데이터 변화','inferred',f'{source}가 표준 deque라면 맨 왼쪽 항목을 제거합니다. 탐색 방식은 미확인입니다.',x.lineno)
        elif typ in ('list','deque') and attr=='pop':
            add('데이터 변화','inferred',f'{source}가 {typ}라면 끝 항목을 제거해 반환합니다.',x.lineno)
            if evidence:
                rule(x,'최근에 넣은 후속 항목을 먼저 꺼내는 구조로 이웃을 탐색하면 DFS에 적합합니다.',
                     '먼저 넣은 항목부터 꺼내려면 deque의 왼쪽을 사용합니다.',
                     '꺼내는 방향을 바꾸면 방문 순서와 처음 찾는 경로가 바뀔 수 있습니다.',support=[model.origins[x],*evidence])
        elif not typ:
            note='호출 대상의 자료형이 불명확해 제거 순서를 확인할 수 없습니다.'
            if isinstance(model.parents.get(x),ast.Yield) and any(isinstance(a,ast.While) for a in model.ancestors(x)):
                note+=' 반복 반환만으로 DFS 여부를 판단할 수 없습니다.'
            add('한계','unknown',note,x.lineno)
    seen=next((x for x in nodes if isinstance(x,(ast.Set,ast.SetComp)) or
               isinstance(x,ast.Call) and model.called.get(x)=='set'),None)
    if seen:
        rule(seen,'집합은 같은 값의 중복을 없애거나 방문 여부를 기록할 때 유용합니다.',
             '입력 순서도 필요하면 dict.fromkeys를 고려합니다. 리스트는 중복을 허용합니다.',
             '해시할 수 없는 항목은 집합에 추가할 수 없습니다.',
             '해시와 비교 비용이 일정하고 충돌이 적으면 n개에서 집합 생성은 평균 시간 O(n), 고유 값 k개에 공간 O(k)입니다.')
    lookup=next((x for x in calls if isinstance(x.func,ast.Attribute) and x.func.attr in ('get','setdefault')
                 and model.types.get(x)=='dict'),None)
    mem=next((x for x in nodes if isinstance(x,ast.Compare) and any(isinstance(o,(ast.In,ast.NotIn)) for o in x.ops)),None)
    if mem and not model.types.get(mem):
        add('한계','unknown','포함 검사의 대상 타입이 불명확합니다. 선형 순회라면 n개에서 최악 O(n)이지만 실제 비용은 미확인입니다.',mem.lineno)
    if lookup or mem and model.types.get(mem) in ('list','dict','set'):
        rule(lookup or mem,'같은 키를 반복 조회한다면 해시 색인으로 탐색량을 줄일 수 있습니다.',
             '조회가 한 번이면 리스트 순회가 색인 구축 비용을 줄입니다.',
             '딕셔너리로 바꾸면 같은 키에 여러 값이 있을 때 보존 규칙이 필요합니다.',
             '항목 n개, 상수 비교·해시 비용을 가정하면 리스트 포함 검사는 최악 O(n), dict/set 조회는 평균 O(1), 충돌 시 O(n)입니다. 색인은 추가 공간 O(n)입니다.')
    pair=next((pair for n in nodes if isinstance(n,ast.While) and (pair:=model.binary(n))),None)
    middle=pair[0] if pair else next((x for x in calls if model.called.get(x) in
              ('bisect.bisect','bisect.bisect_left','bisect.bisect_right')),None)
    if middle:
        rule(middle,'정렬된 구간의 중간을 기준으로 후보를 절반씩 줄이면 이진 탐색이 가능합니다.',
             '정렬이 보장되지 않으면 선형 탐색이 단순합니다.',
             '양 끝 경계를 갱신하지 않으면 종료되지 않거나 마지막 값을 놓칠 수 있습니다.',
             '길이 n인 배열에서 접근·비교 O(1), 매번 절반 축소, 슬라이스 없는 반복 구현이라면 시간 O(log n), 보조 공간 O(1)입니다.',support=[pair[1].lineno,pair[1].end_lineno] if pair else [])
    for typ,reason,effect in [
        (ast.If,'입력에 따라 다른 동작을 선택합니다.','조건을 제거하면 다른 분기의 입력에도 본문이 실행되거나 필요한 처리가 사라질 수 있습니다.'),
        (ast.ExceptHandler,'예외 종류에 따라 실패를 처리할 수 있습니다.','제거하면 해당 예외가 호출자로 전파될 수 있습니다.'),
        (ast.Await,'I/O 대기 중 다른 작업에 실행 기회를 줄 수 있습니다.','await를 제거하면 코루틴의 결과 대신 대기 객체가 전달될 수 있습니다.'),
        (ast.For,'같은 처리를 각 항목에 적용합니다.','빈 입력은 반복 본문을 건너뜁니다. 초기값과 마지막 결과를 확인하세요.')]:
        n=next((x for x in nodes if isinstance(x,typ)),None)
        if n:
            if typ is ast.If:
                reason=ast.unparse(n.test)[:100]+'이 참일 때 '+ast.unparse(n.body[0]).splitlines()[0][:100]+' 구문으로 들어갑니다.'
            elif typ is ast.ExceptHandler and n.type:
                reason=ast.unparse(n.type)[:80]+' 예외에 대한 처리 경로입니다.'
            add('경계 조건','inferred',reason+' '+effect,n.lineno)
    from .why_values import example
    for d in defs[:16]:
        example(d,add,start,end)
    if level=='beginner' and flow:
        x=flow[0]
        add('쉽게 보기','inferred',f'{x.lineno}행 · '+types[type(x)]+' · '+ast.unparse(x).splitlines()[0][:110],x.lineno)
    return names[:16]
