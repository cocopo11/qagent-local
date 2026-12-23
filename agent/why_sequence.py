"""순수 정수 누적 함수의 제한된 문법만 산술로 대조한다. 소스를 import하지 않는다."""
import ast
import operator
import re

OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,
     ast.Mod:operator.mod,ast.FloorDiv:operator.floordiv}
TESTS={ast.Lt:operator.lt,ast.Gt:operator.gt,ast.Eq:operator.eq,ast.NotEq:operator.ne,
       ast.LtE:operator.le,ast.GtE:operator.ge}


def small(value):
    if type(value)!=int or value.bit_length()>48:raise ValueError
    return value


def number(node,values):
    if type(node)==ast.Constant:return small(node.value)
    if type(node)==ast.Name:return values[node.id]
    if type(node)==ast.UnaryOp and type(node.op) in (ast.USub,ast.UAdd):
        return number(node.operand,values)*(-1 if isinstance(node.op,ast.USub) else 1)
    if type(node)==ast.BinOp:
        return small(OPS[type(node.op)](number(node.left,values),number(node.right,values)))
    raise ValueError


def accumulation(fn,query,add):
    if type(fn)!=ast.FunctionDef or fn.decorator_list:return
    a=fn.args
    params=a.posonlyargs+a.args
    if len(params)!=1 or a.vararg or a.kwarg or a.kwonlyargs:return
    name=params[0].arg
    body=fn.body[1:] if ast.get_docstring(fn) is not None else fn.body
    if len(body)!=3:return
    init,loop,ret=body
    if not (isinstance(init,ast.Assign) and len(init.targets)==1 and isinstance(init.targets[0],ast.Name)
            and isinstance(loop,ast.For) and not loop.orelse and isinstance(loop.target,ast.Name)
            and isinstance(loop.iter,ast.Name) and loop.iter.id==name and isinstance(ret,ast.Return)
            and isinstance(ret.value,ast.Name) and ret.value.id==init.targets[0].id):return
    total=ret.value.id
    item=loop.target.id
    if len({total,item,name})!=3 or len(loop.body)!=1:return
    stmt=loop.body[0]
    guard=None
    if isinstance(stmt,ast.If):
        if stmt.orelse or len(stmt.body)!=1:return
        guard=stmt.test
        if not isinstance(guard,ast.Compare) or len(guard.ops)!=1 or type(guard.ops[0]) not in TESTS:return
        stmt=stmt.body[0]
    if not (isinstance(stmt,ast.AugAssign) and isinstance(stmt.target,ast.Name) and stmt.target.id==total
            and type(stmt.op) in OPS):return
    try:
        start=number(init.value,{})
        for e in [stmt.value]+([guard] if guard else []):
            if sum(1 for _ in ast.walk(e))>32:return
            for n in ast.walk(e):
                if isinstance(n,ast.Name) and n.id not in (item,total):return
                if type(n) not in (ast.Name,ast.Load,ast.Constant,ast.BinOp,ast.UnaryOp,ast.USub,ast.UAdd,
                                   ast.Compare,*OPS,*TESTS):return
                if isinstance(n,ast.Constant):small(n.value)
                if isinstance(n,ast.Compare) and n is not guard:return
    except (ValueError,KeyError,ArithmeticError,RecursionError):return
    refs=[init.lineno,loop.lineno,stmt.lineno,ret.lineno]
    if guard:refs.append(guard.lineno)
    condition=' · '+ast.unparse(guard)+'일 때만' if guard else ''
    add('누적 규칙','fact',f'{total}의 초기값은 {start}입니다. {name}의 항목을 순서대로 보며{condition} {ast.unparse(stmt)} 연산을 수행하고 {total}을 반환합니다.',init.lineno,support=refs)
    add('선택 이유','inferred','이전 누적값만 유지하므로 각 단계의 결과 목록을 만들지 않아도 됩니다. 빈 목록이면 초기값이 반환됩니다.',loop.lineno,support=refs)
    add('복잡도','inferred','고정 크기 정수 목록 n개에서 연산마다 상수 시간이 든다면 한 번 순회해 시간 O(n), 입력을 제외한 추가 공간 O(1)입니다.',loop.lineno,support=refs)
    add('대안','inferred','각 단계의 값을 목록에 모으면 잘못된 갱신 지점을 찾기 쉽지만 n개 상태를 저장해야 합니다.',stmt.lineno,support=refs)
    add('변경 영향','inferred',f'{total}의 초기값을 바꾸면 빈 입력의 반환값도 바뀝니다. 호출부에서 빈 목록의 기댓값을 먼저 확인하세요.',ret.lineno,support=refs)
    if any(isinstance(x,(ast.Mod,ast.FloorDiv)) for x in ast.walk(loop)):
        add('예외 가능성','inferred','나머지나 정수 나눗셈을 평가할 때 제수가 0이면 ZeroDivisionError가 발생합니다.',loop.lineno,support=refs)
    matches=re.findall(r'(?<![\w.])'+re.escape(fn.name)+r'\(\s*(\[[\s,+0-9-]{0,160}\])\s*\)',query)
    if len(matches)!=1:return
    try:
        expr=ast.parse(matches[0],mode='eval').body
        if type(expr)!=ast.List or len(expr.elts)>12:return
        if any(not (isinstance(n,ast.Constant) or isinstance(n,ast.UnaryOp)
                    and isinstance(n.operand,ast.Constant)) for n in expr.elts):return
        xs=[number(n,{}) for n in expr.elts]
        val=start
        parts=[]
        for i,x in enumerate(xs):
            values={item:x,total:val}
            ok=guard is None or TESTS[type(guard.ops[0])](number(guard.left,values),number(guard.comparators[0],values))
            old=val
            if ok:val=small(OPS[type(stmt.op)](val,number(stmt.value,values)))
            parts.append(f'{item}={x} · {old}→{val}' if ok else f'{item}={x} · 건너뜀 ({val})')
    except ZeroDivisionError:
        add('입력 추적','inferred',f'정수 목록 가정에서 {i+1}번째 항목 {item}={x} 처리 중 ZeroDivisionError가 발생해 반환에 도달하지 않습니다.',loop.lineno,support=refs)
        return
    except (SyntaxError,ValueError,KeyError,ArithmeticError,RecursionError):return
    note=f'{fn.name} 정적 계산 결과 {val} · {total}={start}에서 시작 · '+(' / '.join(parts) or '반복 0회')
    if len(note)>550:note=note[:480]+'… 중간 단계 일부 생략'
    add('입력 추적','inferred',note,ret.lineno,support=refs)
    return val
