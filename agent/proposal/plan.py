"""사용자 요청에서 가상 변경의 한계를 정한다. 모델은 이 목록을 확장할 수 없다."""
from dataclasses import dataclass,field
from pathlib import PurePosixPath
import os
import re
from agent.repository.explorer import safe_relative,classify
from .authority import Authority,build,selections
from agent.repository.graph import impact
from agent.terminal.constraints import paths,words
from agent.terminal.tools import allowed,own,protected,guard
from agent.terminal.session import signature


def permitted(repo,path,create=False):
    safe_relative(path)
    if not path.endswith('.py') or not repo.scan.permitted(path) or (own(repo) and protected(path)):
        raise ValueError('제외 정책 또는 Python 대상 제한')
    current=repo.root
    for part in path.split('/'):
        current=current/part
        if current.is_symlink() or (current!=repo.root/path and current.exists() and not current.is_dir()):
            raise ValueError('링크 또는 잘못된 상위 경로')
    if create:
        if os.path.lexists(current):
            raise ValueError('새 경로에 기존 파일이 있습니다.')
    elif not repo.db.execute('SELECT 1 FROM files WHERE path=?',(path,)).fetchone():
        raise ValueError('제외되었거나 없는 파일입니다.')
    return path


def checksum(repo,path):
    row=repo.db.execute('SELECT hash FROM files WHERE path=?',(path,)).fetchone()
    return row[0] if row else None


@dataclass
class Plan:
    project:str
    stamp:str
    request:str
    action:str
    targets:dict
    references:list
    forbidden:list
    focus:dict
    tests:list
    impact:list
    preserve:bool=True
    restrictions:list=field(default_factory=list)
    inventory:dict=field(default_factory=dict)

    authority:Authority|None=None

    def describe(self,model=False):
        rows=['계획 · '+self.request,'기준 WORKTREE · 실제 파일 적용 없음']
        for i,(p,h) in enumerate(self.targets.items(),1):
            rows.append(f"{i}. "+('수정 ' if h else '추가 ')+p+' '+self.focus.get(p,''))
            if self.inventory.get(p):
                rows.append('   현재 선언 · '+', '.join(self.inventory[p]))
        for label,values in [('참고',self.references),('변경 금지',self.forbidden+self.restrictions),
                             ('호출 영향 후보',self.impact),('관련 테스트',self.tests)]:
            if values:
                rows.append(label+' · '+', '.join(values[:12]))
        rows.append(('공개 호출 규약 유지' if self.preserve else '명시한 API 변경 검토')+' · 예외·호출부 회귀 위험 · AST와 의존성 비교')
        if self.authority and not model:
            rows.append(self.authority.describe())
        return '\n'.join(rows)


def make_plan(repo,session,q,action,previous=None,inherited=()):
    guard(q)
    if session.project!=repo.id or session.stamp!=signature(repo):
        raise ValueError('이전 근거 만료 · 다시 선택하세요.')
    combined='\n'.join([*inherited,q])
    c=paths(combined)
    if inherited and c.no_tests and not paths(q).no_tests and re.search('테스트.*(?:추가|생성|작성|만들)',words(q)):
        raise ValueError('이전 테스트 변경 금지 조건과 충돌합니다.')
    if re.search('하지\\s*(?:않지|말지)|아직 수정하지 마',words(q)):
        raise ValueError('확인할 변경 요청을 명확히 지정하세요.')
    if c.conflict or c.new_only and c.existing_only:
        raise ValueError('포함과 금지 지시가 충돌합니다.')
    tests=action=='testgen' or bool(re.search('테스트.*(?:작성|생성|추가|만들)',q) and not c.no_tests)
    targets=c.include[:]
    refs=c.reference[:]
    denied=c.forbid[:]
    focus={}
    restrictions=[]
    if previous:
        previous.authority.verify(previous)
        if set(c.include)&set(previous.forbidden+previous.references):
            raise ValueError('이전 금지 또는 참고 파일을 변경할 수 없습니다.')
        if previous.project!=repo.id or previous.stamp!=session.stamp:
            raise ValueError('오래된 제안입니다.')
        targets=list(dict.fromkeys([*previous.targets,*targets]))
        refs+=previous.references
        denied+=previous.forbidden
        restrictions+=previous.restrictions
        focus.update(previous.focus)
    tree=set(repo.tree())
    if c.denied_dirs:
        denied.extend(p for p in tree.union(targets) if any(p.startswith(d+'/') for d in c.denied_dirs))
        restrictions.extend('제외 경로 '+d for d in c.denied_dirs)
    if c.directories and not targets:
        raise ValueError('변경할 디렉터리 안의 파일을 지정하세요.')
    name=''
    original=combined
    if not targets and re.search('문제|R[0-9]+-',q):
        if not session.problems:
            raise ValueError('참조할 검토 항목이 없습니다.')
        follow=session.follow(q)
        locations=[]
        for record in session.last:
            match=re.match(r'R\d+-\d+ \[([^\]]+)@(HEAD|INDEX|WORKTREE) L(\d+)\]',record)
            if not match:
                raise ValueError('검토 위치를 다시 확인하세요.')
            locations.append(match.groups())
        if not locations:
            raise ValueError('문제의 원문 위치가 없습니다.')
        for path,v,line in locations:
            targets.append(path)
            row=repo.db.execute("SELECT qualified FROM symbols WHERE path=? AND kind IN ('method','function') AND start<=? AND end>=? ORDER BY end-start LIMIT 1",(path,line,line)).fetchone()
            if row:
                if path in focus and focus[path]!=row[0]:
                    raise ValueError('같은 파일의 문제는 함수별로 요청하세요.')
                focus[path]=row[0]
        if any(v!='WORKTREE' for _,v,_ in locations):
            from agent.terminal.tools import changes
            report=changes(repo,'unstaged',True)
            if not report['complete'] or any(x['path'] in targets for x in report['diff']):
                raise ValueError('검토 버전과 WORKTREE 차이 또는 확인 불가 · 작업 트리를 다시 리뷰하세요.')
            if any(v=='HEAD' for _,v,_ in locations):
                raise ValueError('이전 버전 문제입니다. WORKTREE를 다시 리뷰하세요.')
        q=follow
    if not name and re.search('이 함수|해당 함수|그 함수|이 클래스|기존 호출',q):
        name=session.symbol
        if not name and not targets:
            raise ValueError('대상 심볼을 먼저 선택하세요.')
    inventory={}
    with allowed(repo) as view:
        allow,deny=selections(view,original,targets,name,previous)
        if allow:
            if not targets:
                targets=list(allow)
            for p,names in allow.items():
                if len(names)==1:
                    focus[p]=names[0]
                else:
                    focus.pop(p,None)
        if not targets and deny:
            targets=list(deny)
        if not targets and not c.new_only and not re.search('새(?:로운)? (파일|모듈)',q):
            selected=session.targets or session.files[:1]
            if len(selected)>1:
                raise ValueError('후보 파일이 여럿입니다. 변경 경로를 지정하세요.')
            targets=selected[:1]
        if c.new_only or '기존 파일 금지' in restrictions:
            restrictions.append('기존 파일 금지')
            refs.extend(p for p in targets if p in tree)
            targets=[p for p in targets if p not in tree]
        if c.no_tests or '테스트 변경 금지' in restrictions:
            restrictions.append('테스트 변경 금지')
            denied.extend(p for p in targets if classify(p,'')[1])
        if c.existing_only or '새 파일 금지' in restrictions:
            restrictions.append('새 파일 금지')
            targets=[p for p in targets if p in tree]
        if tests:
            sources=[p for p in targets if not classify(p,'')[1]]
            if action=='testgen' or not previous and not re.search('구현도|함께|동시에|코드와',q):
                refs.extend(sources)
                targets=[p for p in targets if p not in sources]
            if not any(classify(p,'')[1] for p in targets):
                if not sources:
                    raise ValueError('테스트 대상 파일을 지정하세요.')
                targets.append('tests/test_'+PurePosixPath(sources[0]).stem+'.py')
        if not targets and not c.include and (c.new_only or re.search('새(?:로운)? (파일|모듈|함수|클래스)',q)):
            targets=['new_module.py']
            refs+=session.files[:1]
        targets=list(dict.fromkeys(p for p in targets if p not in denied))
        if previous and set(previous.targets)-set(targets):
            raise ValueError('기존 대상 변경 금지 · 제외할 파일을 먼저 명시하세요.')
        if not targets or len(targets)>10:
            raise ValueError('변경 가능한 Python 파일을 1~10개 지정하세요.')
        affected=[]
        related=[]
        hashes={}
        if tests:
            # 신규 시험 파일에는 아직 참조가 없다. 대상 구현의 호출 관계에서 찾는다.
            for p in list(dict.fromkeys(refs))[:10]:
                if p in tree and p not in c.exclude and p.endswith('.py'):
                    related.extend(x['path'] for x in impact(view.db,p,24)['candidates'] if x['test'])
        for p in targets:
            if any(p.startswith(d.removeprefix('제외 경로 ')+'/') for d in restrictions if d.startswith('제외 경로 ')):
                raise ValueError('제외된 디렉터리입니다.')
            if c.directories and not any(p.startswith(d+'/') for d in c.directories):
                raise ValueError('지정한 디렉터리 밖입니다.')
            if ('테스트 변경 금지' in restrictions and classify(p,'')[1]) or p in denied:
                raise ValueError('변경 금지 대상')
            new=p not in tree
            if new and c.ranges:
                raise ValueError('행 범위에는 기존 파일이 필요합니다.')
            if new and ('새 파일 금지' in restrictions or not (tests or action=='generate' or (previous and p in previous.targets) or re.search('추가|생성|새|만들|작성',q))):
                raise ValueError('경로가 없거나 제외되었습니다. 새 파일이면 생성을 명시하세요.')
            permitted(repo,p,new)
            hashes[p]=checksum(repo,p)
            if not new:
                inventory[p]=[row[0] for row in view.db.execute(
                    "SELECT qualified FROM symbols WHERE path=? AND kind IN ('class','method','function') ORDER BY start LIMIT 8",(p,))
                    if not focus.get(p) or row[0]==focus[p]]
                for dep in impact(view.db,p,24)['candidates']:
                    (related if dep['test'] else affected).append(dep['path'])
                refs.extend(r[0] for r in view.db.execute("SELECT DISTINCT target_path FROM edges WHERE path=? AND target_path IS NOT NULL LIMIT 5",(p,)))
        refs=list(dict.fromkeys(p for p in refs+related if p not in targets and p not in c.exclude and (p not in denied or p in c.reference) and p in tree and p.endswith('.py')))
        for p in refs:
            permitted(repo,p)
    affected=[p for p in affected if p not in denied]
    related=[p for p in related if p not in denied]
    if session.scope=='staged' and not previous:
        from agent.terminal.tools import changes
        report=changes(repo,'unstaged',True)
        if not report['complete'] or any(x['path'] in targets for x in report['diff']):
            restrictions.append('INDEX와 차이 가능 · 현재 WORKTREE만 사용')
    plan=Plan(repo.id,session.stamp,q,action,hashes,refs,list(dict.fromkeys(denied)),focus,related,affected,
                not re.search('(?:시그니처|API) 변경 허용',q),list(dict.fromkeys(restrictions)),inventory)
    if previous and previous.preserve:
        plan.preserve=True
    plan.authority=build(repo,plan,original,c,allow,deny,previous.authority if previous else None)
    return plan
