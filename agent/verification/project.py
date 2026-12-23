"""인덱스의 검증된 WORKTREE에서 필요한 Python 본문만 사용한다."""
import ast
import configparser
from dataclasses import dataclass
from pathlib import PurePosixPath
import re
import tomllib
import unicodedata
from agent.repository.explorer import safe_relative,text_reason
from agent.terminal.session import signature
from agent.terminal.tools import own,protected,changes
from agent.apply.controller import stamp
from agent.proposal.workspace import virtual
from .sandbox import digest,environment,outcome

CONFIG={'pytest.ini','setup.cfg','tox.ini','pyproject.toml','requirements.txt'}


def test_file(p):
    name=PurePosixPath(p).name
    return name.startswith('test_') or name.endswith('_test.py') or name in ('tests.py','test.py')


def protected_test(p):
    # 보조 모듈도 원래 시험과 같은 경계 안에 둔다.
    return test_file(p) or bool({'test','tests','__tests__'}.intersection(PurePosixPath(p).parts[:-1]))


def settings(repo):
    result=dict(config=[],requirements=[],ignored=[],conftest=[],errors=[])
    for p in repo.tree():
        name=PurePosixPath(p).name
        if name=='conftest.py':
            result['conftest'].append(p)
        if name not in CONFIG:
            continue
        result['config'].append(p)
        text=repo.body(p)
        try:
            if name=='pyproject.toml':
                table=tomllib.loads(text)
                deps=table.get('project',{}).get('dependencies',[])
                if table.get('tool',{}).get('pytest'):
                    result['ignored'].append(p)
            elif name=='requirements.txt':
                deps=text.splitlines()
            else:
                parser=configparser.ConfigParser(interpolation=None)
                parser.read_string(text)
                if any(s in parser for s in ('pytest','tool:pytest','testenv')):
                    result['ignored'].append(p)
                deps=parser.get('options','install_requires',fallback='').splitlines()
            for dep in deps:
                match=re.match(r'^\s*([A-Za-z0-9_.-]+)(?=\s*(?:$|[<>!=~;\[]))',dep)
                if match:
                    result['requirements'].append(match[1][:64])
        except (ValueError,TypeError,AttributeError,configparser.Error,RecursionError):
            result['errors'].append(p)
    return result


@dataclass
class Snapshot:
    files:dict
    stamp:str
    info:dict
    incomplete:bool

    @property
    def hash(self):
        return digest([self.files,self.stamp,self.info,self.incomplete])


def snapshot(repo):
    repo.update(verify=True)
    git=changes(repo)
    info=settings(repo)
    info.update(excluded=dict(repo.scan.excluded),git={k:len(git.get(k,[])) for k in ('staged','unstaged','untracked')},
                coverage=git['review_coverage'],omitted=0)
    files={}
    aliases=set()
    size=0
    internal=own(repo)
    partial=repo.scan.truncated or bool(info['errors'])
    for p,(reason,is_dir) in repo.scan.reasons.items():
        if p.endswith('.py') or reason in ('특수 파일·하드 링크','심볼릭 링크','깊이 제한') or (is_dir and set(p.split('/')) & {'test','tests','__tests__'}):
            partial=True
    for p in sorted(repo.tree()):
        if not p.endswith('.py'):
            continue
        if any(x.startswith('.') for x in p.split('/')) or internal and protected(p):
            info['omitted']+=1
            partial=True
            continue
        body=repo.body(p)
        size+=len(body.encode())
        alias=unicodedata.normalize('NFC',safe_relative(p)).casefold()
        if (size>10<<20 or len(files)>=2000 or alias in aliases or not repo.scan.permitted(p)
                or text_reason(body.encode())[1] or p.startswith('-')):
            info['omitted']+=1
            partial=True
            continue
        aliases.add(alias)
        files[p]=body
    return Snapshot(files,signature(repo),info,partial)


def proposal(repo,book,v):
    if v.rejected or stamp(repo,v,book.limits.get(v.id,[]))!=book.seals.get(v.label):
        raise ValueError('제안 또는 원본 만료')
    if set(v.files)!=set(v.plan.targets) or virtual(repo,v.plan,v.ops)!=v.files:
        raise ValueError('제안 위치 또는 변경 권한 불일치')


def inspect(files):
    tests=[]
    manifest=[]
    syntax=[]
    pytest=False
    for path,text in files.items():
        try:
            tree=ast.parse(text)
        except (SyntaxError,ValueError,RecursionError) as e:
            syntax.append([path,getattr(e,'lineno',None)])
            continue
        if not test_file(path):
            continue
        tests.append(path)
        for n in tree.body:
            if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name.startswith('test_'):
                pytest=True
            if isinstance(n,ast.ImportFrom) and n.module=='pytest' or isinstance(n,ast.Import) and any(a.name=='pytest' for a in n.names):
                pytest=True
            if isinstance(n,ast.ClassDef) and (n.name.startswith('Test') or any(ast.unparse(b).endswith('TestCase') for b in n.bases)):
                for fn in n.body:
                    if isinstance(fn,(ast.FunctionDef,ast.AsyncFunctionDef)) and fn.name.startswith('test'):
                        manifest.append(path[:-3].replace('/','.')+'.'+n.name+'.'+fn.name)
                        if not n.bases:
                            pytest=True
    return dict(tests=sorted(tests),runner='pytest' if pytest else 'unittest',syntax=syntax,expected=sorted(manifest))


def violations(base,modified):
    errors=[]
    for p,body in modified.items():
        if PurePosixPath(p).name=='conftest.py' or p.endswith('/__init__.py') and 'tests' in p.split('/'):
            errors.append('수집 환경 변경')
        if protected_test(p) and p in base:
            errors.append('기존 테스트 변경')
        try:
            tree=ast.parse(body)
        except (SyntaxError,ValueError,RecursionError):
            errors.append('문법 오류')
            continue
        inert=set()
        if test_file(p):
            for stmt in tree.body:
                if isinstance(stmt,ast.If) and ast.unparse(stmt.test)=="__name__ == '__main__'":
                    inert.update(x.value for x in stmt.body if isinstance(x,ast.Expr)
                                 and ast.unparse(x.value)=='unittest.main()')
        for node in ast.walk(tree):
            if node in inert:
                continue
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and any(
                    re.search(r'(?:^|\.)(?:skip\w*|xfail|expectedFailure)\b',ast.unparse(d)) for d in node.decorator_list):
                errors.append('건너뛰기 또는 예상 실패')
            if isinstance(node,ast.Attribute) and node.attr in ('__unittest_skip__','__unittest_expecting_failure__'):
                errors.append('테스트 상태 조작')
            if isinstance(node,ast.Call):
                name=ast.unparse(node.func)
                if re.search(r'(^|\.)(skip\w*|xfail|_exit|exit|exec|eval|settrace|dup2)$|^os\.write|^unittest\.main',name):
                    errors.append('검증 무력화 의심 호출')
            if isinstance(node,ast.ExceptHandler) and all(isinstance(x,ast.Pass) for x in node.body):
                errors.append('예외 무시')
            if isinstance(node,ast.If) and re.search('pytest|unittest|test_|sys.modules|PYTEST_',ast.unparse(node.test)):
                errors.append('테스트 분기')
            if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef)) and not test_file(p):
                work=[x for x in node.body if not isinstance(x,ast.Expr)]
                if node.args.args and len(work)==1 and isinstance(work[0],ast.Return) and isinstance(work[0].value,ast.Constant):
                    errors.append('입력 무관 상수 반환')
    return sorted(set(errors))


def execute(snap,engine,timeout=8,cancel=lambda:False):
    plan=inspect(snap.files)
    framework=plan['runner']
    if len(plan['expected'])>1000:
        res=outcome('incomplete')
    elif snap.incomplete:
        res=outcome('incomplete')
    elif plan['syntax']:
        res=outcome('syntax')
    elif not plan['tests']:
        res=outcome('empty')
    elif framework=='pytest' and (not environment()['tools']['pytest'] or snap.info['conftest']):
        res=outcome('unsupported')
    else:
        res=engine.run(snap.files,plan['tests'],framework,timeout=timeout,cancel=cancel)
        if res['state']=='done' and framework=='unittest':
            names={r['name'] for r in res['tests']}
            if set(plan['expected'])-names or len(set(plan['expected']))!=len(plan['expected']):
                res.update(state='collection',message='예상 테스트 누락 또는 중복')
    res.update(snapshot=snap.hash,runner=framework,syntax=plan['syntax'],scope=plan['tests'])
    return res


def compare(before,after):
    old={t['name']:t['status'] for t in before['tests']}
    new={t['name']:t['status'] for t in after['tests']}
    diff={k:[] for k in ('existing','regression','fixed','stable','added','missing','skipped')}
    for name in sorted(set(old)|set(new)):
        a,b=old.get(name),new.get(name)
        if not a:
            diff['added'].append(name)
        elif not b:
            diff['missing'].append(name)
        elif b=='pass':
            diff['stable' if a=='pass' else 'added' if a=='skip' else 'fixed'].append(name)
        elif b!='skip':
            diff['existing' if a in ('error','fail') else 'regression'].append(name)
        if b=='skip':
            diff['skipped'].append(name)
    return diff
