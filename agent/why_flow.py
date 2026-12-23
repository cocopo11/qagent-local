"""제한적 지역 자료 흐름. 불명확한 바인딩은 버리고 실제 코드를 실행하지 않는다."""
import ast
import io
import tokenize
from collections import defaultdict

DEFS=(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)
SCOPES=DEFS+(ast.Lambda,ast.ListComp,ast.SetComp,ast.DictComp,ast.GeneratorExp)
BUILTINS={'list','set','dict','len','tuple'}
TYPES={'collections.deque':'deque','typing.Deque':'deque','typing.List':'list','typing.Dict':'dict',
       'typing.Set':'set','list':'list','set':'set','dict':'dict'}


def first(d):
    return min([x.lineno for x in d.decorator_list]+[d.lineno])


def comments(lines):
    try:
        for token in tokenize.generate_tokens(io.StringIO('\n'.join(lines)).readline):
            if token.type==tokenize.COMMENT:
                yield token.start[0],token.string
    except (IndentationError,tokenize.TokenError):
        return


def name(n):
    return n.id if isinstance(n,ast.Name) else ''


def uses(n):
    return {x.id for x in ast.walk(n) if isinstance(x,ast.Name) and isinstance(x.ctx,ast.Load)}


def writes(n):
    return {x.id for x in ast.walk(n) if isinstance(x,ast.Name) and isinstance(x.ctx,(ast.Store,ast.Del))}


class Flow:
    def __init__(self,tree):
        self.tree=tree
        self.parents={c:x for x in ast.walk(tree) for c in ast.iter_child_nodes(x)}
        self.defs=[n for n in ast.walk(tree) if isinstance(n,DEFS)]
        self.types={}
        self.origins={}
        self.called={}
        self.decorators={}
        self.block(tree.body,{},tree)

    def ancestors(self,n):
        while n in self.parents:
            n=self.parents[n]
            yield n

    def owner(self,node):
        return next((x for x in self.ancestors(node) if isinstance(x,SCOPES)),self.tree)

    def symbol(self,d):
        return '.'.join(x.name for x in reversed([d,*self.ancestors(d)]) if isinstance(x,DEFS)) or '<module>'

    def at(self,line):
        return min((d for d in self.defs if first(d)<=line<=d.end_lineno),
                   key=lambda d:d.end_lineno-first(d),default=self.tree)

    def resolve(self,x,env):
        if isinstance(x,ast.Attribute):
            return self.resolve(x.value,env)+'.'+x.attr
        key=name(x)
        return env.get(key,(key if key in BUILTINS else '',0))[0]

    def value(self,x,env):
        if isinstance(x,ast.Call):
            return TYPES.get(self.resolve(x.func,env),'')
        if isinstance(x,(ast.Dict,ast.DictComp)):return 'dict'
        if isinstance(x,(ast.List,ast.ListComp)):return 'list'
        if isinstance(x,(ast.Set,ast.SetComp)):return 'set'
        return self.resolve(x,env)

    def scan(self,n,env):
        if isinstance(n,SCOPES):return
        if isinstance(n,ast.Call):
            self.called[n]=self.resolve(n.func,env)
            if isinstance(n.func,ast.Attribute):
                self.types[n]=self.value(n.func.value,env)
                self.origins[n]=env.get(name(n.func.value),('',n.lineno))[1]
        if isinstance(n,ast.Compare):
            self.types[n]=self.value(n.comparators[-1],env)
        for c in ast.iter_child_nodes(n):
            self.scan(c,env)

    def block(self,stmts,env,scope):
        for n in stmts:
            line=n.lineno
            if isinstance(n,DEFS):
                for dec in n.decorator_list:
                    self.decorators[dec]=self.resolve(dec.func if isinstance(dec,ast.Call) else dec,env)
                child=env.copy()
                if not isinstance(n,ast.ClassDef):
                    for key in writes(n):
                        child[key]=('',line)
                    for arg in [*n.args.posonlyargs,*n.args.args,*n.args.kwonlyargs,n.args.vararg,n.args.kwarg]:
                        if not arg:continue
                        a=arg.annotation
                        if isinstance(a,ast.Subscript):a=a.value
                        val=self.resolve(a,env)
                        child[arg.arg]=(TYPES.get(val,''),line)
                self.block(n.body,child,n)
                env[n.name]=('',line)
            elif isinstance(n,(ast.Import,ast.ImportFrom)):
                for a in n.names:
                    key=a.asname or a.name.split('.')[0]
                    value=((n.module or '')+'.'+a.name if isinstance(n,ast.ImportFrom) and not n.level
                           else (a.name if a.asname else key) if isinstance(n,ast.Import) else '')
                    env[key]=(value,line)
            elif isinstance(n,(ast.Assign,ast.AnnAssign)):
                if n.value is None:continue
                self.scan(n.value,env)
                val=self.value(n.value,env)
                for target in (n.targets if isinstance(n,ast.Assign) else [n.target]):
                    for key in writes(target):
                        env[key]=(val if name(target) else '',line)
                for x in ast.walk(n.value):
                    if isinstance(x,ast.NamedExpr):env[name(x.target)]=('',line)
            elif any(isinstance(x,ast.stmt) for x in ast.iter_child_nodes(n)) or isinstance(n,(ast.Match,ast.Try)):
                inner=env.copy()
                if isinstance(n,(ast.For,ast.AsyncFor,ast.While)):
                    for key in writes(n):inner[key]=('',line)
                for x in ast.iter_child_nodes(n):
                    if isinstance(x,(ast.ExceptHandler,ast.match_case)):self.block(x.body,inner.copy(),scope)
                    elif not isinstance(x,ast.stmt):self.scan(x,inner)
                for attr in ('body','orelse','finalbody'):
                    self.block(getattr(n,attr,[]),inner.copy(),scope)
                for x in ast.walk(n):
                    if isinstance(x,(ast.Import,ast.ImportFrom)):
                        for a in x.names:env[a.asname or a.name.split('.')[0]]=('',line)
                for key in writes(n):env[key]=('',line)
            else:
                self.scan(n,env)
                for key in writes(n):env[key]=('',line)

    def traversal(self,x):
        if not isinstance(x.func,ast.Attribute) or x.args or x.keywords:return None
        target=name(x.func.value)
        if not target:return None
        loop=next((a for a in self.ancestors(x) if isinstance(a,(ast.While,*SCOPES))),None)
        if not isinstance(loop,ast.While) or target not in uses(loop.test):return None
        assignment=self.parents[x]
        if not isinstance(assignment,ast.Assign):return None
        popped=name(assignment.targets[0])
        if not popped:return None
        def local(node):
            return self.owner(node)==self.owner(x) and node.lineno>x.lineno
        for c in ast.walk(loop):
            if not isinstance(c,ast.Call) or not local(c) or not isinstance(c.func,ast.Attribute):continue
            if name(c.func.value)!=target or c.func.attr not in ('append','extend') or len(c.args)!=1:continue
            if popped in uses(c.args[0]) and isinstance(c.args[0],(ast.Subscript,ast.Call,ast.Attribute)):
                return loop.lineno,c.lineno
            for a in self.ancestors(c):
                if isinstance(a,ast.For) and popped in uses(a.iter) and writes(a.target)&uses(c.args[0]):
                    return loop.lineno,c.lineno
        return None

    def binary(self,loop):
        test=loop.test
        if not isinstance(test,ast.Compare) or len(test.ops)!=1 or not isinstance(test.ops[0],(ast.Lt,ast.LtE)):return
        lo,hi=name(test.left),name(test.comparators[0])
        if not lo or not hi or lo==hi:return
        for idx,stmt in enumerate(loop.body):
            if not isinstance(stmt,ast.Assign) or len(stmt.targets)!=1:continue
            mid=name(stmt.targets[0])
            b=stmt.value
            if not mid or mid in (lo,hi) or not isinstance(b,ast.BinOp):continue
            offset=isinstance(b.op,ast.Add) and name(b.left)==lo
            if offset:b=b.right
            if not (isinstance(b,ast.BinOp) and isinstance(b.op,ast.FloorDiv) and isinstance(b.right,ast.Constant)
                    and b.right.value==2 and isinstance(b.left,ast.BinOp)):continue
            pair=b.left
            if offset:
                if not (isinstance(pair.op,ast.Sub) and (name(pair.left),name(pair.right))==(hi,lo)):continue
            elif not (isinstance(pair.op,ast.Add) and {name(pair.left),name(pair.right)}=={lo,hi}):continue
            for branch in loop.body[idx+1:]:
                if not isinstance(branch,ast.If) or not isinstance(branch.test,ast.Compare):continue
                if not any(isinstance(t,ast.Subscript) and name(t.slice)==mid for t in ast.walk(branch.test)):continue
                sides=[]
                for part in (branch.body,branch.orelse):
                    updates=set()
                    for t in part:
                        if not isinstance(t,ast.Assign) or len(t.targets)!=1:continue
                        bound=name(t.targets[0])
                        val=t.value
                        if name(val)==mid or (isinstance(val,ast.BinOp) and name(val.left)==mid and
                                isinstance(val.right,ast.Constant) and val.right.value==1 and
                                isinstance(val.op,ast.Add if bound==lo else ast.Sub)):
                            updates.add(bound)
                    sides.append(updates)
                if {lo,hi}==set.union(*sides) and all(len(side)==1 for side in sides):
                    return stmt,branch

