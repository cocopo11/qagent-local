"""코드를 로드하지 않고 변경 전후 선언, 이름, 정적 호출을 비교한다."""
import ast
import builtins
import symtable
from agent.codegrade import FUNCTION,effective_body,assertion
from agent.repository.explorer import classify


def module(p):
    return p[:-3].replace('/','.').removesuffix('.__init__')


def inspect(sources,known,removed):
    faults=set()
    cautions=set()
    api={}
    graph={p:[] for p in sources}
    calls=[]
    exports={}
    imports=[]
    parsed=True
    for path,text in sources.items():
        try:
            tree=ast.parse(text)
            symbols=symtable.symtable(text,path,'exec')
        except (SyntaxError,ValueError,RecursionError) as error:
            parsed=False
            faults.add(f'{path} 구문 오류 L{getattr(error,"lineno",0)}')
            continue
        def names(table):
            for s in table.get_symbols():
                if s.is_global() and s.is_referenced() and s.get_name() not in exports[path] and not hasattr(builtins,s.get_name()) and s.get_name()!='__file__':
                    cautions.add(f'{path} 미정의 또는 import 누락 후보 {s.get_name()}')
            for child in table.get_children():
                names(child)
        exports[path]={s.get_name() for s in symbols.get_symbols() if s.is_assigned() or s.is_imported()}
        names(symbols)
        if 'TODO' in text:
            cautions.add(path+' TODO 잔존')
        test=classify(path,text)[1]
        aliases={}
        def declarations(owner,prefix=''):
            for n in owner.body:
                if not isinstance(n,FUNCTION+(ast.ClassDef,)):
                    continue
                key=(path,prefix+n.name)
                if key in api:
                    faults.add(path+' 중복 정의 '+key[1])
                api[key]=n
                body=effective_body(n)
                if not body or (len(body)==1 and isinstance(body[0],ast.Raise) and body[0].exc and 'NotImplementedError' in ast.unparse(body[0].exc)):
                    faults.add(path+' 미구현 '+key[1])
                if isinstance(n,ast.ClassDef):
                    if test and n.name.startswith('Test') and not any(getattr(x,'name','').startswith('test') for x in body):
                        cautions.add(path+' 테스트 메서드 확인 필요 '+n.name)
                    declarations(n,key[1]+'.')
                elif test and n.name.startswith('test'):
                    if not assertion(n):
                        cautions.add(path+' assertion 확인 필요 '+key[1])
                    if prefix and not owner.name.startswith('Test') and not any('TestCase' in ast.unparse(b) for b in owner.bases):
                        cautions.add(path+' 테스트 클래스 수집 확인 필요 '+prefix)
        declarations(tree)
        for node in ast.walk(tree):
            if isinstance(node,(ast.Import,ast.ImportFrom)):
                for a in node.names:
                    mod=a.name
                    member=''
                    if isinstance(node,ast.ImportFrom):
                        mod=node.module or ''
                        if node.level:
                            mod='.'.join(filter(None,[*path[:-3].split('/')[:-node.level],mod]))
                        member=a.name
                    if mod in removed or mod and mod not in known and any(k.startswith(mod.split('.')[0]+'.') for k in known):
                        if not any(k.startswith(mod+'.') for k in known):
                            cautions.add(path+' 모듈 확인 필요 '+mod)
                    dep=known.get(mod)
                    if dep:
                        if dep not in graph[path]:
                            graph[path].append(dep)
                        if member:
                            imports.append((path,dep,member))
                            aliases[a.asname or member]=(dep,member)
            if isinstance(node,ast.Call) and isinstance(node.func,ast.Name):
                calls.append((path,node,aliases))
    for p,d,name in imports:
        if d in exports and name!='*' and name not in exports[d] and module(d)+'.'+name not in known:
            cautions.add(f'{p} 가져올 이름 확인 필요 {d} {name}')
    for path,call,aliases in calls:
        name=call.func.id
        fn=api.get(aliases.get(name,(path,name)))
        if not isinstance(fn,FUNCTION) or any(isinstance(a,ast.Starred) for a in call.args) or any(not k.arg for k in call.keywords):
            continue
        a=fn.args
        args=a.posonlyargs+a.args
        given={k.arg for k in call.keywords}
        required={x.arg for x in args[:len(args)-len(a.defaults)]}|{x.arg for x,v in zip(a.kwonlyargs,a.kw_defaults) if v is None}
        if (len(call.args)>len(args) and not a.vararg or required-given-{x.arg for x in args[:len(call.args)]}
                or not a.kwarg and given-{x.arg for x in a.args+a.kwonlyargs}):
            cautions.add(f'{path} 호출 인자 불일치 후보 {name}')
    return faults,cautions,api,graph,parsed


def contract(n):
    if isinstance(n,ast.ClassDef):
        return ('class',*[ast.unparse(b) for b in n.bases])
    a=n.args
    return (type(n).__name__,len(a.posonlyargs),[x.arg for x in a.posonlyargs+a.args],
            [x.arg for x in a.kwonlyargs],getattr(a.vararg,'arg',None),getattr(a.kwarg,'arg',None),
            [ast.unparse(x) if x else None for x in a.defaults+a.kw_defaults],
            [ast.unparse(d) for d in n.decorator_list])


def validate(repo,plan,files,removed=()):
    known={module(p):p for p in repo.tree() if p.endswith('.py')}
    paths=list(dict.fromkeys([*files,*plan.references,*plan.impact[:20]]))
    old={p:repo.body(p) for p in paths if p in known.values() and p.endswith('.py')}
    before,warnings,api,_,_=inspect(old,known,set())
    current={**old,**files}
    after,advice,new,graph,parsed=inspect(current,{**known,**{module(p):p for p in files}},
                                          {module(p) for p in removed if module(p) not in known})
    changes=[]
    for k,n in api.items():
        if k[0] not in files or k[1].startswith('_'):
            continue
        other=new.get(k)
        if not other or contract(n)!=contract(other):
            changes.append('공개 선언 변경 '+' '.join(k))
        elif isinstance(n,FUNCTION):
            def hints(f):
                return [ast.unparse(a) if a else '' for a in [f.returns,*[x.annotation for x in f.args.posonlyargs+f.args.args+f.args.kwonlyargs]]]
            if any(x and x!=y for x,y in zip(hints(n),hints(other))):
                changes.append('기존 타입 선언 변경 '+' '.join(k))
    for p,text in files.items():
        if p in old and len(old[p])>2000 and len(set(old[p].splitlines())-set(text.splitlines()))>len(old[p].splitlines())*.65:
            advice.add(p+' 대규모 재작성 확인')
    order=[]
    def visit(p,stack):
        if p in stack:
            advice.add(p+' 순환 의존 후보')
        elif p not in order:
            for dep in graph[p]:
                if dep in files:
                    visit(dep,stack|{p})
            order.append(p)
    for p in files:
        visit(p,set())
    errors=sorted(after-before)+(changes if plan.preserve else [])
    notes=sorted(advice-warnings)+([] if plan.preserve else changes)
    from agent.verification.project import protected_test
    evidence=[]
    if any(protected_test(path) for path in files):
        from .expectations import compare_expectations
        conflicts,coverage=compare_expectations(old,files,plan.request)
        errors.extend(conflicts)
        evidence.append(coverage)
    return dict(status='실패' if errors or not parsed else '주의' if notes or evidence else '정적 통과',
                new=errors,existing=sorted(before|warnings),warnings=notes,expectations=evidence,dependencies=graph,order=order,
                parsed=parsed,compatible=not changes,functional=None)
