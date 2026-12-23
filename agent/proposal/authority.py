"""모델 입력과 독립적인 WORKTREE 권한. 구간은 유니코드 문자 단위 반개구간이다."""
import ast
from dataclasses import dataclass
import re
from agent.repository.parser import module_name
from agent.repository.explorer import classify
from agent.terminal.constraints import PATH,language,mentions,polarity,versions

DEF=(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)
IDENT=re.compile(r'(?<![A-Za-z0-9_.])([A-Za-z_]\w*?(?:\.[A-Za-z_]\w*?)*)(?=[^a-zA-Z0-9_.]|\.(?![a-zA-Z_])|$)(\(\))?',re.ASCII)


def selections(view,q,targets,hint,previous=None):
    """한 절에서 이름 여러 개를 찾아 전체 소속을 확인한다."""
    text=PATH.sub(' ',language(q))
    text=re.sub(r'\bL\d+|[A-Za-z_]+(?=\s+(?:디렉터리|폴더))',' ',text)
    text=re.sub(r'([A-Za-z_]\w*)\s*클래스\s*(?:안의|내의|의|안에서)\s*([A-Za-z_]\w*)',r'\1.\2',text,flags=re.ASCII)
    text=re.sub('생성자',' __init__',text)
    if re.search(r'[^\W\d_][\w]*[^\x00-\x7f]\(\)',text):
        raise ValueError('ASCII 심볼 또는 파일과 행 범위를 지정하세요.')
    # 새 파일의 함수 시그니처에서 선언한 인자에는 기존 심볼 권한을 부여하지 않는다.
    params=set()
    if targets and not any(view.db.execute('SELECT 1 FROM files WHERE path=?',(p,)).fetchone() for p in targets):
        for sig in re.finditer(r'[a-zA-Z_]\w*\(([a-zA-Z_, ]+)\)\s*함수[를을]?\s*(?:작성|생성|만들)',text):
            params.update(a.strip() for a in sig[1].split(','))
    items=[]
    for m in IDENT.finditer(text):
        name=m[1]
        tail=text[m.end():]
        if name in params and re.match(r'의\s',tail) and not polarity(tail):continue
        if name in ('API','HEAD','INDEX','WORKTREE','staged','unstaged','Git') or re.fullmatch('[PL]\\d+',name):
            continue
        if re.match(r'(을|를)\s*(호출|사용|참조|저장)',tail):
            continue
        role=re.match(r'\s*(?:라는\s*)?(함수|클래스|메서드|부분|쪽|로직|내부)',tail)
        if role:
            tail=tail[role.end():]
        if not (role or m[2] or '.' in name or polarity(tail) or
                re.match(r'\s*(?:만|와|과|은|는|을|를|의|에 한해|에서|수정|변경|고쳐|리팩토링)',tail)):
            continue
        items.append((m.start(),m.end()+(role.end() if role else 0),name))
    entries=[(n,text[b:items[i+1][0] if i+1<len(items) else None]) for i,(_,b,n) in enumerate(items)]
    if re.search(r'\w+\([^)]*[A-Za-z_][^)]*\)(?:만|의|을|를|\s+수정)',text) and not re.search('추가|생성|작성|만들',text):
        raise ValueError('심볼은 이름 또는 빈 괄호로 지정하세요.')
    if not entries and hint:
        entries=[(hint,'')]
    allowed={}
    denied={}
    exclusive={n for n,tail in mentions(entries) if not polarity(tail) and
               (re.match(r'\s*(?:만|에\s*한(?:해|해서|정))',tail) or re.search(r'오직\s*'+re.escape(n)+r'(?![a-zA-Z_0-9])',text))}
    for name,tail in mentions(entries):
        neg=polarity(tail) or bool(exclusive and name not in exclusive)
        rows=list(view.db.execute("""SELECT path,qualified FROM symbols WHERE kind IN ('function','class','method')
              AND (qualified=? OR name=? OR substr(qualified,-length(?)-1)='.'||?)""",[name]*4))
        rows=[(p,n) for p,n in rows if not targets or p in targets]
        if not rows:
            if (not neg and not hint and '.' not in name and re.search('추가|작성|새로|생성|만들',text)
                    and not re.match(r'\s*(?:만|의|에)',tail) and not re.search('수정|변경|반환값만|본문만',tail)):
                continue
            raise ValueError('심볼을 확인하세요. '+name)
        if len(rows)>1 and not neg:
            raise ValueError('대상 심볼을 구분하세요. '+', '.join(n for p,n in rows[:10]))
        for p,n in rows:
            dest=denied if neg else allowed
            if n not in dest.setdefault(p,[]):
                dest[p].append(n)
    if any(set(vals)&set(denied.get(p,())) for p,vals in allowed.items()):
        raise ValueError('허용·금지 심볼 충돌')
    if allowed and targets and set(targets)-set(allowed) and re.search(r'(?:함수|메서드|클래스|\)|[A-Za-z_])만',text):
        raise ValueError('파일과 심볼 범위를 각각 지정하세요.')
    if not previous and denied and not allowed and not re.search('나머지|새 함수|추가|다른 부분',text):
        raise ValueError('변경할 심볼을 명시하세요.')
    return allowed,denied


def nodes(path,tree):
    found={}
    def visit(parent,prefix):
        for n in ast.iter_child_nodes(parent):
            key=prefix
            if isinstance(n,DEF):
                key=prefix+'.'+n.name
                if key in found:
                    raise ValueError('중복 선언으로 범위 확인 불가 · '+key)
                found[key]=n
            visit(n,key)
    visit(tree,module_name(path))
    return found


def offsets(body):
    return [0]+[m.end() for m in re.finditer('\n',body)]


def pos(body,starts,row,col):
    a=starts[row-1]
    return a+len(body[a:a+col].encode()[:col].decode())


def span(body,starts,n,whole=False):
    a=pos(body,starts,n.lineno,n.col_offset)
    b=pos(body,starts,n.end_lineno,n.end_col_offset)
    if whole:
        first=min([n.lineno]+[d.lineno for d in n.decorator_list])
        return starts[first-1],b
    return a,b


def intersect(left,right):
    return tuple((max(a,c),min(b,d)) for a,b in left for c,d in right if max(a,c)<min(b,d))


@dataclass(frozen=True)
class Rule:
    path:str
    sha:str|None
    symbols:tuple
    denied:tuple
    rows:tuple
    blocked:tuple
    windows:tuple
    bans:tuple
    section:str
    signature:bool
    add_only:bool

    def accepts(self,a,b):
        return (any(x<=a<=b<=y for x,y in self.windows) and
                not any(a<y and b>x or a==b and x<=a<=y for x,y in self.bans))


@dataclass(frozen=True)
class Authority:
    project:str
    stamp:str
    action:str
    objective:str
    request:str
    basis:str
    rules:tuple
    references:tuple
    forbidden:tuple
    directories:tuple
    denied_dirs:tuple
    create:bool
    modify:bool
    delete:bool
    api:bool
    tests:bool
    parent:object=None

    def rule(self,path):
        for r in self.rules:
            if r.path==path:
                return r
        raise ValueError('변경 권한이 없는 경로')

    def verify(self,plan):
        if (self.project,self.stamp,self.action,self.request,self.api)!=(plan.project,plan.stamp,plan.action,plan.request,plan.preserve):
            raise ValueError('권한과 계획 불일치')
        if (dict((r.path,r.sha) for r in self.rules)!=plan.targets or tuple(plan.references)!=self.references
                or tuple(plan.forbidden)!=self.forbidden):
            raise ValueError('대상 또는 금지 조건 변조')
        for r in self.rules:
            p=r.path
            if (p in self.forbidden or p in self.references or
                    self.directories and not any(p.startswith(d+'/') for d in self.directories)
                    or any(p.startswith(d+'/') for d in self.denied_dirs)
                    or not self.tests and classify(p,'')[1] or not (self.create if r.sha is None else self.modify)):
                raise ValueError('제안 권한 위반 · '+p)

    def describe(self):
        lines=['변경 권한 · '+self.basis+' · '+self.action]
        for r in self.rules:
            lines.append('허용 '+r.path+' '+' '.join(r.symbols)+' '+r.section+' '+', '.join(f'L{x}-{y}' for x,y in r.rows))
            lines.append('위치 '+str(r.windows)+' · 시그니처 '+('고정' if r.signature else 'API 정책 적용'))
            if r.denied or r.blocked:
                lines.append('금지 '+' '.join(r.denied)+' '+str(r.blocked))
        lines+=['금지 '+x for x in self.forbidden+tuple(d+'/' for d in self.denied_dirs)]
        lines+=[' · '.join(k+(' 허용' if v else ' 금지') for k,v in [('신규',self.create),('기존',self.modify),('구간 삭제',self.delete),('테스트',self.tests)])]
        return '\n'.join(lines)


def build(repo,plan,q,c,allow,deny,previous):
    text=PATH.sub(' ',language(q))
    if versions(q)[0] or re.search('HEAD|INDEX',text):
        raise ValueError('변경 제안은 WORKTREE 기준으로 요청하세요.')
    if re.search(r'\d+\s*(?:행|줄)|(?:행|줄)\s*\d+|범위만|라인만|\bL\d+',text) and not (c.ranges or c.blocked_ranges):
        raise ValueError('파일과 행 범위를 함께 지정하세요.')
    if re.search('반환 부분|반환값만|반환문만|반환 계산만|return문만',text):
        section='반환'
    elif re.search('내부만|본문만|몸체만',text):
        section='본문'
    elif re.search('선언만|시그니처만',text):
        section='선언'
    else:
        section=''
    fixed=bool(re.search('시그니처.*(?:유지|그대로|금지)|본문만|이름.*유지',text))
    append=bool(re.search('기존 함수.*(?:말|마|금지|유지|그대로)',text))
    if re.search('다른 메서드|나머지 메서드',text) and not allow and not plan.focus:
        raise ValueError('변경할 메서드를 지정하세요.')
    if re.search('데코레이터만',text):
        section='데코레이터'
    if section and not allow and not plan.focus:
        raise ValueError('본문, 선언, 반환문은 심볼을 지정하세요.')
    rules=[]
    for p,h in plan.targets.items():
        prior=previous.rule(p) if previous and any(r.path==p for r in previous.rules) else None
        if previous and not prior and (p not in c.include and not (classify(p,'')[1] and '테스트' in text) or p in previous.references):
            raise ValueError('기존 참고 자료 또는 명시하지 않은 경로')
        body=repo.body(p) if h else ''
        starts=offsets(body)
        names=tuple(allow.get(p,())) or (prior.symbols if prior else ()) or ((plan.focus[p],) if p in plan.focus else ())
        forbidden=tuple(dict.fromkeys([*deny.get(p,()),*(prior.denied if prior else ())]))
        rows=tuple((x,y) for path,x,y in c.ranges if path==p)
        blocked=tuple((x,y) for path,x,y in c.blocked_ranges if path==p)
        mode=section if names else ''
        if prior:
            rows=rows or prior.rows
            blocked=tuple(dict.fromkeys([*prior.blocked,*blocked]))
            mode=mode or prior.section
        def interval(x,y):
            if not 1<=x<=y<=len(body.splitlines()):
                raise ValueError('행 번호가 파일 밖입니다.')
            end=starts[y] if y<len(starts) else len(body)
            return starts[x-1],len(body[:end].rstrip('\r\n'))
        windows=tuple(interval(*pair) for pair in rows) or ((0,len(body)),)
        bans=[interval(*pair) for pair in blocked]
        if names or forbidden or append:
            mapping=nodes(p,ast.parse(body))
            if not set(names+forbidden)<=mapping.keys():
                raise ValueError('정의 위치를 확인할 수 없습니다.')
            bans.extend(span(body,starts,mapping[n],True) for n in forbidden)
            selected=[]
            for name in names:
                n=mapping[name]
                a,b=span(body,starts,n,True)
                if mode=='반환':
                    returns=[x for x in ast.walk(n) if isinstance(x,ast.Return) and not any(z is not n and isinstance(z,DEF) and z.lineno<=x.lineno<=z.end_lineno for z in ast.walk(n))]
                    for ret in returns:
                        lo,hi=span(body,starts,ret)
                        prefix=body[starts[ret.lineno-1]:lo]
                        selected.append((lo if prefix.strip() else starts[ret.lineno-1],hi))
                elif mode=='본문':
                    selected.append((span(body,starts,n.body[0])[0],b))
                elif mode=='데코레이터':
                    if not n.decorator_list:
                        raise ValueError('기존 데코레이터가 없습니다.')
                    selected.append((a,starts[n.lineno-1]))
                elif mode=='선언':
                    selected.append((starts[n.lineno-1],span(body,starts,n.body[0])[0]))
                else:
                    selected.append((a,b))
            if names:
                windows=intersect(windows,selected)
        if prior:
            windows=intersect(windows,prior.windows) if h and body else prior.windows
            bans+=list(prior.bans)
        if prior and names and prior.symbols and not all(any(n==s or n.startswith(s+'.') for s in prior.symbols) for n in names):
            raise ValueError('기존 심볼 권한 확대 금지')
        if not windows or any(x<=a and b<=y for a,b in windows for x,y in bans):
            raise ValueError('허용 범위가 없거나 금지 범위와 충돌합니다.')
        rules.append(Rule(p,h,names,forbidden,rows,blocked,windows,tuple(set(bans)),mode,
                          fixed or bool(prior and prior.signature),append or bool(prior and prior.add_only)))
    policy=Authority(repo.id,plan.stamp,plan.action,previous.objective if previous else plan.request,plan.request,
        'WORKTREE',tuple(rules),tuple(plan.references),tuple(plan.forbidden),
        tuple(c.directories) or (previous.directories if previous else ()),
        tuple(c.denied_dirs)+(previous.denied_dirs if previous else ()),
        any(r.sha is None for r in rules) and not c.existing_only,
        any(r.sha for r in rules) and not c.new_only,
        not bool(re.search('삭제\\s*금지|삭제하지|추가만',text)) and (not previous or previous.delete),
        plan.preserve,not c.no_tests and (not previous or previous.tests),previous)
    policy.verify(plan)
    return policy


def structural(rule,old,new,edits):
    """범위 밖 선언의 소속, 보호 원문과 경계 양쪽의 문법 구조를 재검사한다."""
    if not old or not (rule.symbols or rule.denied or rule.rows or rule.blocked or rule.signature or rule.add_only):
        return
    try:
        before,after=ast.parse(old),ast.parse(new)
    except (SyntaxError,RecursionError) as exc:
        raise ValueError('변경 후 구문 구조 확인 불가') from exc
    left,right=nodes(rule.path,before),nodes(rule.path,after)
    a,b=offsets(old),offsets(new)
    def fragment(text,starts,node):
        x,y=span(text,starts,node,True)
        return text[x:y]
    for key,node in left.items():
        start,end=span(old,a,node,True)
        protected=key in rule.denied or rule.add_only or not any(x<end and y>start for x,y in rule.windows)
        if key not in right:
            if protected or rule.signature or rule.symbols or rule.rows or rule.blocked:
                raise ValueError('외부 선언 또는 소속이 변경되었습니다.')
            continue
        other=right[key]
        if protected and fragment(old,a,node)!=fragment(new,b,other):
            raise ValueError('금지 선언 변경 · '+key)
        if rule.signature or rule.section=='본문':
            def header(n):
                return [(k,ast.dump(x) if isinstance(x,ast.AST) else str([ast.dump(t) for t in x]) if isinstance(x,list) else x)
                        for k,x in ast.iter_fields(n) if k!='body']
            if type(node)!=type(other) or header(node)!=header(other):
                raise ValueError('시그니처 또는 데코레이터 변경')
        if key in rule.symbols and rule.section in ('선언','데코레이터'):
            if [ast.dump(s) for s in node.body]!=[ast.dump(s) for s in other.body]:
                raise ValueError('선언 외부 본문 변경')
        if key in rule.symbols and rule.section=='반환':
            # 반환문 안에서 형제 문장 또는 별도 분기 삽입 방지
            class IgnoreReturns(ast.NodeTransformer):
                def visit_Return(self,n):
                    return ast.Return(value=None)
            from copy import deepcopy
            if ast.dump(IgnoreReturns().visit(deepcopy(node)))!=ast.dump(IgnoreReturns().visit(deepcopy(other))):
                raise ValueError('반환문 외부 변경')
    if rule.rows or rule.blocked:
        delta=0
        for edit in sorted(edits,key=lambda e:e['start']):
            for key,node in left.items():
                lo,hi=span(old,a,node,True)
                if lo<=edit['start']<=edit['end']<=hi:
                    start,end=span(new,b,right[key],True)
                    x=edit['start']+delta
                    if x<start or x+len(edit['new'].rstrip())>end:
                        raise ValueError('행 변경이 원래 소속 밖으로 확장되었습니다.')
            delta+=len(edit['new'])-(edit['end']-edit['start'])
        # 원래 승인되지 않은 행의 문장 소유자와 토큰 구조가 바뀌면 거절한다.
        def context(tree,lines,modified):
            result=[]
            def walk(n,parents):
                if isinstance(n,ast.stmt):
                    lo,hi=span(new if modified else old,lines,n)
                    if not any(x<hi and y>lo or x==y and lo<=x<hi for x,y in changed):
                        result.append((parents,ast.dump(n)))
                        return
                    parents=parents+((type(n).__name__,getattr(n,'name','')),)
                for child in ast.iter_child_nodes(n):
                    walk(child,parents)
            walk(tree,())
            return result
        changed=[(e['start'],e['end']) for e in edits]
        original=context(before,a,False)
        changed=[]
        delta=0
        for e in sorted(edits,key=lambda e:e['start']):
            x=e['start']+delta
            changed.append((x,x+len(e['new'])))
            delta+=len(e['new'])-(e['end']-e['start'])
        if original!=context(after,b,True):
            raise ValueError('행 범위 밖 문장 구조 변경')
    if rule.add_only:
        if [ast.dump(n) for n in before.body]!=[ast.dump(n) for n in after.body[:len(before.body)]] or not all(isinstance(n,DEF) for n in after.body[len(before.body):]):
            raise ValueError('기존 구현 유지 · 새 선언만 추가할 수 있습니다.')
    if rule.symbols or rule.rows or rule.blocked:
        for key in right.keys()-left.keys():
            if not any(key.startswith(n+'.') and isinstance(left[n],ast.ClassDef) for n in rule.symbols):
                raise ValueError('허용 범위 외부로 새 선언이 추가되었습니다.')
        # 소유자 경계를 벗어난 삽입 및 들여쓰기를 탐지한다.
        def outside(tree,table,starts,body):
            selected={id(table[n]) for n in rule.symbols}
            class Mask(ast.NodeTransformer):
                def generic_visit(self,n):
                    if id(n) in selected:
                        return ast.Pass()
                    return super().generic_visit(n)
            return ast.dump(Mask().visit(tree))
        if rule.symbols and outside(before,left,a,old)!=outside(after,right,b,new):
            raise ValueError('심볼 외부로 변경이 확장되었습니다.')
