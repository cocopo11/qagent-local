"""Bounded interpretation of an explicit subset. No eval, exec, imports or project globals."""
import ast
import json
import operator

from agent.why import require
from agent.why_values import OPS

UNSUPPORTED = '지원하지 않는 구문 또는 값입니다. 제한된 정수·목록 함수만 검사합니다.'
CALLS = {'max':max, 'min':min, 'abs':abs, 'len':len, 'sum':sum}
ALLOWED = (ast.Return, ast.Pass, ast.Expr, ast.Constant, ast.Assign, ast.AugAssign,
           ast.Name, ast.Load, ast.Store, ast.If, ast.For, ast.Compare, ast.BinOp,
           ast.UnaryOp, ast.USub, ast.UAdd, ast.Not, ast.BoolOp, ast.And, ast.Or,
           ast.IfExp, ast.Call, ast.Subscript, ast.List, *OPS)


def bounded(x):
    if type(x) is list:
        require(len(x) <= 100 and all(type(y) is int and y.bit_length()<=63 for y in x), UNSUPPORTED)
    else:
        require(x is None or type(x) in (bool,int) and x.bit_length()<=63, UNSUPPORTED)
    return x


def validate(code):
    require(type(code) is str and len(code.encode()) <= 16000, UNSUPPORTED)
    tree = ast.parse(code)
    require(len(tree.body)==1 and isinstance(tree.body[0],ast.FunctionDef), UNSUPPORTED)
    fn=tree.body[0]
    a=fn.args
    compile(tree,'<function>','exec',dont_inherit=True)
    def simple(annotation):
        return (annotation is None or isinstance(annotation,ast.Name) and annotation.id in ('int','bool','list')
                or isinstance(annotation,ast.Subscript) and isinstance(annotation.value,ast.Name)
                and annotation.value.id=='list' and isinstance(annotation.slice,ast.Name) and annotation.slice.id=='int')
    require(not (fn.decorator_list or a.kwonlyargs or a.kwarg or a.vararg or a.defaults or getattr(fn,'type_params',[]))
            and simple(fn.returns) and all(simple(x.annotation) for x in a.posonlyargs+a.args),
            '현재 검사는 기본값 없는 위치 인자와 정수·목록 타입만 지원합니다.')
    nodes=list(ast.walk(ast.Module(body=fn.body,type_ignores=[])))
    locals_={x.arg for x in a.args+a.posonlyargs} | {x.id for x in nodes if isinstance(x,ast.Name) and isinstance(x.ctx,ast.Store)}
    for x in nodes:
        if isinstance(x, ast.Module):
            continue
        require(isinstance(x, ALLOWED), UNSUPPORTED)
        if isinstance(x,ast.Expr):
            require(isinstance(x.value,ast.Constant) and type(x.value.value) is str, UNSUPPORTED)
        if isinstance(x,ast.Call):
            require(isinstance(x.func,ast.Name) and x.func.id in CALLS and x.func.id not in locals_
                    and x.func.id!=fn.name and not x.keywords, UNSUPPORTED)
        if isinstance(x,ast.Assign):
            require(len(x.targets)==1 and isinstance(x.targets[0],ast.Name),UNSUPPORTED)
        if isinstance(x,(ast.For,ast.AugAssign)):
            require(isinstance(x.target,ast.Name),UNSUPPORTED)
    return fn


def cases(raw):
    require(isinstance(raw,str) and len(raw)<=8000,'검사 입력은 8,000자까지 지원합니다.')
    def unique(pairs):
        require(len(dict(pairs))==len(pairs),'예시에 중복 키가 있습니다.')
        return dict(pairs)
    rows=json.loads(raw,object_pairs_hook=unique)
    require(type(rows) is list and 1<=len(rows)<=20,'입력과 기대값을 1~20개 작성하세요.')
    for row in rows:
        require(type(row) is dict and set(row)=={'args','expected'} and type(row['args']) is list
                and len(row['args'])<=12, '각 예시에 args 배열과 expected가 필요합니다.')
        for value in [*row['args'],row['expected']]:
            bounded(value)
    return rows


def run(fn, args):
    names=[x.arg for x in fn.args.posonlyargs+fn.args.args]
    require(len(names)==len(args) and len(set(names))==len(names), '위치 인자 개수를 확인하세요.')
    env=dict(zip(names,args))
    left=4000

    def tick():
        nonlocal left
        left-=1
        require(left>=0,'예시 계산 한도를 넘었습니다.')

    def binary(op,a,b):
        require(type(a) in (int,bool) and type(b) in (int,bool), UNSUPPORTED)
        return bounded(OPS[type(op)](a,b))

    def value(n):
        tick()
        if isinstance(n,ast.Constant):
            return bounded(n.value)
        if isinstance(n,ast.Name):
            return env[n.id]
        if isinstance(n,ast.List):
            return bounded([value(x) for x in n.elts])
        if isinstance(n,ast.Subscript):
            return bounded(value(n.value)[value(n.slice)])
        if isinstance(n,ast.UnaryOp):
            return bounded({ast.USub:operator.neg,ast.UAdd:operator.pos,ast.Not:operator.not_}[type(n.op)](value(n.operand)))
        if isinstance(n,ast.BinOp):
            return binary(n.op,value(n.left),value(n.right))
        if isinstance(n,ast.Compare):
            a=value(n.left)
            for op,rhs in zip(n.ops,n.comparators):
                b=value(rhs)
                if not OPS[type(op)](a,b):
                    return False
                a=b
            return True
        if isinstance(n,ast.IfExp):
            return value(n.body if value(n.test) else n.orelse)
        if isinstance(n,ast.BoolOp):
            for x in n.values:
                result=value(x)
                if bool(result)==isinstance(n.op,ast.Or):
                    break
            return result
        if isinstance(n,ast.Call):
            require(n.func.id not in env and n.func.id!=fn.name and len(n.args)<=12,UNSUPPORTED)
            return bounded(CALLS[n.func.id](*(value(x) for x in n.args)))
        raise ValueError(UNSUPPORTED)

    def block(stmts):
        for n in stmts:
            tick()
            if isinstance(n,ast.Return):
                return (value(n.value) if n.value else None,)
            if isinstance(n,ast.Assign):
                env[n.targets[0].id]=value(n.value)
            elif isinstance(n,ast.AugAssign):
                env[n.target.id]=binary(n.op,env[n.target.id],value(n.value))
            elif isinstance(n,ast.If):
                ret=block(n.body if value(n.test) else n.orelse)
                if ret:
                    return ret
            elif isinstance(n,ast.For):
                for item in value(n.iter):
                    env[n.target.id]=item
                    ret=block(n.body)
                    if ret:
                        return ret
                ret=block(n.orelse)
                if ret:
                    return ret
            elif not isinstance(n,(ast.Pass,ast.Expr)):
                raise ValueError(UNSUPPORTED)
        return None
    return (block(fn.body) or (None,))[0]


def compare(original, candidate, raw):
    rows=cases(raw)
    def report(code):
        fn=validate(code)
        result=[]
        for row in rows:
            try:
                got=run(fn,row['args'])
                expected=row['expected']
                result.append(dict(value=got, ok=type(got) is type(expected) and got==expected))
            except (ArithmeticError,KeyError,IndexError,TypeError,ValueError,RecursionError):
                result.append(dict(error=True,ok=False))
        return result
    before,after=report(original),report(candidate)
    return dict(before=before,after=after,passed=all(r['ok'] for r in after))
