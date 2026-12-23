"""모델의 제안과 읽기 권한 검사를 분리한다."""
from contextlib import contextmanager
import json
import re
from agent.local.ask import protected
from agent.local.provider import ROOT, count
from agent.repository.context import context
from agent.repository.explorer import SECRET, safe_relative
from agent.repository.git import git_info
from agent.repository.graph import dependencies, impact, references
from agent.repository.review import staged_view
from agent.repository.search import search, symbols

SCHEMA={
    'overview':'','files':'','read':'경로 또는 경로:시작-끝','search':'문자열','symbol':'정의 이름',
    'callers':'호출 대상 이름','callees':'호출하는 함수명','imports':'모듈명 또는 경로',
    'dependencies':'모듈명 또는 경로','tests':'심볼명 또는 경로','impact':'심볼명 또는 경로',
    'status':'','diff':'staged 또는 unstaged',
}


def own(repo):
    return repo.root==ROOT or all(repo.db.execute('SELECT 1 FROM files WHERE path=?',(path,)).fetchone()
           for path in ('agent/local/ask.py','agent/repository/context.py','agent/repository/review.py'))


def guard(text):
    if SECRET.search(text):
        raise ValueError('민감한 내용 차단')
    return text.replace('<|','< |').replace('|>','| >')


def compact(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'))


def bounded(text,limit):
    if count(text)<=limit:
        return text
    lo,hi=0,len(text)
    while hi-lo>1:
        k=(lo+hi)//2
        if count(text[:k])<=limit-12:
            lo=k
        else:
            hi=k
    return text[:lo]+' …[일부 생략]'


def validate(data):
    if not isinstance(data,dict) or set(data)!={'tool','arg'}:
        raise ValueError('도구와 인자 형식 오류')
    tool,arg=data['tool'],data['arg']
    if type(tool)!=str or tool not in SCHEMA or type(arg)!=str or len(arg)>300:
        raise ValueError('허용되지 않은 도구 또는 인자')
    if bool(SCHEMA[tool])!=bool(arg.strip()) or any(ord(c)<32 for c in arg):
        raise ValueError('도구 인자 오류')
    if tool=='diff' and arg not in ('staged','unstaged'):
        raise ValueError('변경 버전 오류')
    if arg and ('/' in arg or '\\' in arg or arg=='..'):
        safe_relative(arg)
    guard(arg)
    return tool,arg


def changes(repo,selection='all',diff=False):
    snaps={'protected':protected if own(repo) else None}
    return git_info(repo,diff,limit=repo.limits.max_files*3,selection=selection,
                    snapshots=snaps,soft=True)


@contextmanager
def allowed(repo):
    hidden={p:None for p in repo.tree() if protected(p)} if own(repo) else {}
    with staged_view(repo,dict(overlay=hidden)) as view:
        yield view


def read_rows(repo,arg):
    m=re.fullmatch(r'(.+):(\d+)-(\d+)',arg)
    p=safe_relative(m[1] if m else arg)
    if not repo.scan.permitted(p) or not repo.db.execute('SELECT 1 FROM files WHERE path=?',(p,)).fetchone():
        raise ValueError('허용되지 않거나 없는 파일')
    lines=repo.body(p).splitlines()
    a,b=(int(m[2]),int(m[3])) if m else (1,min(100,len(lines)))
    if not 1<=a<=b<=len(lines) or b-a>=200:
        raise ValueError('행 범위는 파일 안에서 최대 200행입니다.')
    return p,a,b,lines


def execute(repo,data):
    tool,arg=validate(data)
    with allowed(repo) as view:
        db=view.db
        if tool=='files':
            value=view.tree()[:150]
        elif tool=='overview':
            o=view.overview()
            value={k:o[k] for k in ('entry','directories','languages','framework_candidates','files')}
        elif tool=='read':
            p,a,b,lines=read_rows(view,arg)
            value=f'{p}@WORKTREE '+str(len(lines))+'행\n'+'\n'.join(f'L{i} | {lines[i-1]}' for i in range(a,b+1))
        elif tool=='search':
            value=search(view,arg,'literal',20)['hits']
        elif tool=='symbol':
            value=[{k:r[k] for k in ('path','qualified','start','end','signature')} for r in symbols(db,arg,limit=15)]
        elif tool=='callers':
            value=references(db,arg,'call',20)
        elif tool in ('callees','imports','dependencies'):
            graph=dependencies(db,arg,20)
            if tool=='dependencies':
                value=graph
            else:
                value=[r for r in graph['outgoing'] if r['kind']==('call' if tool=='callees' else 'import')]
        elif tool=='tests':
            paths=impact(db,arg)['definitions']
            value=sorted({r['path'] for r in impact(db,arg)['candidates'] if r['test']}|
                         {p for p, in db.execute('SELECT path FROM files WHERE test') if any(
                             'test_'+f.rsplit('/',1)[-1].split('.')[0] in p for f in paths)})
        elif tool=='impact':
            value=impact(db,arg,20)
        elif tool=='status':
            report=changes(repo)
            value={k:report.get(k) for k in ('branch','review_coverage','staged','unstaged','untracked')}
        elif tool=='diff':
            report=changes(repo,arg,True)
            if not report['git']:
                raise ValueError('Git 정보 확인 불가')
            value=[dict(path=r['path'],version=arg,patch=r['patch']) for r in report['diff']]
    if not value:
        raise ValueError('검색 결과 없음')
    return bounded(guard(value if isinstance(value,str) else compact(value)),1100)


def material(repo,query,length,limit,files=(),explicit=(),selection=None,batch=1,overhead=450,ranges=(),scope=None):
    if scope:
        if scope.project!=repo.id:
            raise ValueError('다른 프로젝트의 요청')
        files,explicit=scope.files,scope.symbols
        selection='all' if scope.selection=='both' else scope.selection or None
        if scope.ranges:
            ranges=[f'{p}:{a}-{b}' for p,a,b in scope.ranges]
            files=[]
    c=context(repo,query,scope=scope,files=files,explicit=explicit,ranges=ranges,budget=length,output=limit,
              overhead=overhead,include_git=bool(selection),selection=selection,batch=batch,
              numbered=True,protected=protected if own(repo) else None)
    for target in c.get('missing_targets',[]):
        if 'reason' in target and files:
            reasons=[v[0] for p,v in repo.scan.reasons.items() if any(f==p or f.startswith(p+'/') for f in files)]
            if reasons:
                raise ValueError('입력 대상 제외 · '+reasons[0])
    if c.get('error') or any('reason' in x for x in c['missing_targets']):
        raise ValueError('대상 확인 불가. '+' '.join(c['warnings']))
    if selection and not c['visible_hunks']:
        raise ValueError('변경 근거 없음. '+c['review_coverage'])
    guard(c['preview'])
    return c
