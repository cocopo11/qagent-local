"""승인 범위 안에서 같은 버전의 호출 근거만 읽는다. 검토로 실행을 시작하지 않는다."""
import ast
from agent.repository.graph import references
from agent.verification.project import protected_test
from .tools import bounded, compact


def context(view, version, book, scope, targets):
    if scope.ranges or scope.compare or scope.selection in ('both','all'):
        return []
    records = []
    paths = set(view.tree())
    used = set()
    for (path,v),fid in list(book.keys.items())[:12]:
        if path not in targets or path not in paths or v!=version or not path.endswith('.py'):
            continue
        lines = book.lines[fid]
        if not lines:
            continue
        symbols = view.db.execute(
            "SELECT id,qualified,start,end FROM symbols WHERE path=? AND kind IN ('function','method') "
            "AND start<=? AND end>=? ORDER BY end-start LIMIT 8",(path,max(lines),min(lines)))
        for sid,name,a,b in symbols:
            if not any(a<=n<=b for n in lines):
                continue
            if scope.symbols and not any(s in (sid,name) or name.endswith('.'+s) for s in scope.symbols):
                continue
            if not scope.symbols and len(lines)<b-a+1 and b-a<=48:
                source=view.body(path).splitlines()
                if all(source[i-1]==lines[i] for i in lines if a<=i<=b and i<=len(source)):
                    records.append(dict(kind='함수',path=path,version=v,line=a,code=bounded('\n'.join(source[a-1:b]),350)))
            for ref in references(view.db,sid,'call',10):
                p,line=ref['path'],ref['line']
                if (p not in paths or p in scope.exclude or p in scope.forbidden or (p,line) in used
                        or any(p.startswith(d+'/') for d in scope.denied_dirs)
                        or scope.directory and not p.startswith(scope.directory+'/')):
                    continue
                if scope.files and p not in scope.files and not scope.deep:
                    continue
                src=view.body(p).splitlines()
                if not 1<=line<=len(src):
                    continue
                used.add((p,line))
                records.append(dict(kind='공개 시험' if protected_test(p) else '호출자',path=p,
                                    version=v,line=line,code=src[line-1][:300]))
                if len(records)>=12:
                    return records
    return records[:12]


def observations(terminal,scope):
    if not scope.deep or scope.selection or scope.ranges or not terminal.runs:
        return []
    from agent.verification.session import valid, errors
    last=next(reversed(terminal.runs.values()))
    if 'baseline' not in last or not valid(terminal,last):
        return []
    output=[]
    for row in errors(last['baseline'])[:8]:
        info=row['issue']
        frames=[(p,n) for p,n in info['frames'] if scope.matches(p)]
        if frames:
            output.append(dict(frames=frames,exception=info['exception']))
    return output


def static_facts(book, targets):
    """재현이 필요한 구문 후보. 모델 적중 건수에 더하지 않는다."""
    facts=[]
    for (path,version),fid in book.keys.items():
        if path not in targets or not path.endswith('.py'):
            continue
        for line,source in book.lines[fid].items():
            try:
                tree=ast.parse(source.strip())
            except (ValueError,SyntaxError,RecursionError):
                continue
            for n in ast.walk(tree):
                if (isinstance(n,ast.Compare) and len(n.ops)==1 and isinstance(n.left,ast.Name)
                        and ast.dump(n.left)==ast.dump(n.comparators[0])):
                    facts.append(dict(path=path,version=version,line=line,kind='같은 이름끼리 비교',code=source[:240]))
                if len(facts)>=6:
                    return facts
    return facts
