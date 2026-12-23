"""입력 하나인 일반 함수의 작은 정수 경로만 추적한다."""
import ast
import operator

OPS={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,
     ast.FloorDiv:operator.floordiv,ast.Mod:operator.mod,
     ast.Eq:operator.eq,ast.NotEq:operator.ne,ast.Lt:operator.lt,
     ast.LtE:operator.le,ast.Gt:operator.gt,ast.GtE:operator.ge}


def example(fn,add,start,end):
    if not isinstance(fn,ast.FunctionDef) or fn.decorator_list:
        return
    a=fn.args
    args=a.posonlyargs+a.args
    if len(args)!=1 or a.kwonlyargs or a.vararg or a.kwarg:
        return
    if any(isinstance(n,(ast.Yield,ast.YieldFrom,ast.Global,ast.Nonlocal)) for n in ast.walk(fn)):
        return
    arg=args[0].arg
    env={arg:4}
    steps=[]
    support=[fn.lineno]

    def value(n):
        if isinstance(n,ast.Name):
            v=env[n.id]
        elif isinstance(n,ast.Constant):
            v=n.value
        elif isinstance(n,ast.UnaryOp):
            v={ast.USub:operator.neg,ast.UAdd:operator.pos,ast.Not:operator.not_}[type(n.op)](value(n.operand))
        elif isinstance(n,ast.BinOp):
            v=OPS[type(n.op)](value(n.left),value(n.right))
        elif isinstance(n,ast.Compare) and len(n.ops)==1:
            v=OPS[type(n.ops[0])](value(n.left),value(n.comparators[0]))
        else:
            raise ValueError
        if type(v) not in (int,bool) or v.bit_length()>64:
            raise ValueError
        return v

    def path(block):
        for n in block:
            if len(steps)>8:
                raise ValueError
            if isinstance(n,ast.Return):
                return n,value(n.value)
            if isinstance(n,ast.Expr) and isinstance(n.value,ast.Constant):
                continue
            support.append(n.lineno)
            if isinstance(n,ast.If):
                yes=bool(value(n.test))
                steps.append(f'{n.lineno}행 조건 '+('참' if yes else '거짓'))
                result=path(n.body if yes else n.orelse)
                if result:
                    return result
            elif isinstance(n,(ast.Assign,ast.AugAssign)):
                if isinstance(n,ast.Assign) and len(n.targets)==1:
                    target,expr=n.targets[0],n.value
                elif isinstance(n,ast.AugAssign):
                    target,expr=n.target,ast.BinOp(n.target,n.op,n.value)
                else:
                    raise ValueError
                if not isinstance(target,ast.Name):
                    raise ValueError
                env[target.id]=value(expr)
                steps.append(f'중간값 {target.id}={env[target.id]}')
            else:
                raise ValueError

    try:
        result=path(fn.body)
    except (KeyError,ValueError,ArithmeticError,RecursionError):
        return
    if result:
        ret,v=result
        if start<=ret.lineno<=end:
            trace=' → '.join([f'함수 입력 {arg}=4',*steps,f'{ret.lineno}행 반환값은 {v}입니다.'])
            if len(trace)<480:
                add('실행 예시','inferred',trace+' 정수 경로의 정적 계산입니다.',ret.lineno,ret.end_lineno,support=support)
