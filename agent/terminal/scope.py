"""리뷰 대상과 비교할 버전을 따로 해석한다."""
from dataclasses import dataclass,field
from agent.repository.parser import PythonFacts
from .constraints import paths,versions,NEG
import re
from agent.repository.explorer import safe_relative
from agent.repository.graph import impact
from agent.repository.search import symbols
from .tools import allowed


@dataclass
class Scope:
    project:str
    review:bool=False
    selection:str=''
    files:list=field(default_factory=list)
    symbols:list=field(default_factory=list)
    ranges:list=field(default_factory=list)
    exclude:list=field(default_factory=list)
    directory:str=''
    compare:bool=False
    follow:bool=False
    affected:bool=False
    deep:bool=False
    references:list=field(default_factory=list)
    forbidden:list=field(default_factory=list)
    denied_dirs:list=field(default_factory=list)

    def matches(self,path):
        return (path not in self.exclude and not any(path.startswith(d+'/') for d in self.denied_dirs) and (not self.directory or path.startswith(self.directory+'/'))
                and (not self.files or path in self.files))

    def filter(self,view,report,snaps):
        if self.affected:
            paths={p for name in self.symbols for p in impact(view.db,name)['definitions']}
            paths.update(r['path'] for name in self.symbols for r in impact(view.db,name)['candidates'])
            if not paths:
                raise ValueError('영향 대상 확인 불가')
            self.files=sorted(paths.intersection(self.files) if self.files else paths)
            if not self.files:
                raise ValueError('영향 범위와 파일의 교집합 없음')
            self.symbols=[]
        result=[]
        identities={}
        names=set(self.symbols)
        for name in self.symbols:
            # 인덱스에서 해석된 가져오기 별칭만 후보로 인정한다.
            head,dot,tail=name.partition('.')
            for r in view.db.execute("SELECT DISTINCT target FROM edges WHERE kind='import' AND alias=? AND target_path IS NOT NULL",(head,)):
                if r[0]:
                    names.add(r[0]+dot+tail)
        for item in report['diff']:
            path=item['path']
            if not self.matches(path) or item.get('old_path') in self.exclude:
                continue
            if self.selection=='both' and item['area']=='untracked':
                continue
            spans={'old':[],'new':[]}
            if self.symbols:
                for side,body in zip(spans,snaps[item['area'],path]):
                    origin=item.get('old_path',path) if side=='old' else path
                    facts=PythonFacts(view.id,origin,body)
                    for sym in facts.symbols:
                        if sym['kind'] not in ('function','class','method'):
                            continue
                        qualified=sym['qualified']
                        local=qualified.removeprefix(facts.module+'.')
                        if names.intersection((qualified,sym['id'],local,sym['name'])):
                            identities[sym['id']]=(origin,qualified)
                            spans[side].append((sym['start'],sym['end']))
            def wanted(h):
                for side in spans:
                    a,b=h[side+'_start'],h[side+'_end']
                    if not a:
                        continue
                    if self.symbols and not any(a<=end and b>=start for start,end in spans[side]):
                        continue
                    if self.ranges and not any(p==path and a<=end and b>=start for p,start,end in self.ranges):
                        continue
                    return True
                return not (self.symbols or self.ranges)
            hunks=list(filter(wanted,item['hunks']))
            if hunks:
                result.append(dict(item,hunks=hunks))
        if len(self.symbols)==1 and len(identities)>1:
            raise ValueError('심볼 후보를 구분하세요. '+', '.join(p+' '+n for p,n in list(identities.values())[:10]))
        report['diff']=result


def parse(repo,s,q,spec=None):
    x=Scope(repo.id)
    x.review=bool(spec or re.search('리뷰|검토|논리 오류|누락|깨질|회귀 가능',q))
    x.compare=bool(re.search('비교|차이',q))
    x.follow=bool(re.search('그 |이 함수|이 클래스|이 파일|방금|번째|마지막|그것|해당|수정 방향|수정된|가장 심각|관련 테스트|호출자|이전 리뷰|문제의|원인|두 변경|문제|그것|R[0-9]+-',q))
    x.deep='심층' in q
    if spec:
        x.deep=x.deep or '--deep' in spec.split()
        spec=re.sub(r'(?<!\S)--deep(?!\S)','',spec).strip() or 'all'
        mode,_,arg=spec.partition(' ')
        arg=arg.strip('"')
        if mode in ('staged','unstaged','all'):
            x.selection=mode
            if arg:
                x.files=[safe_relative(arg)]
        elif mode=='file' and arg:
            x.files=[safe_relative(arg)]
        elif mode=='symbol' and arg:
            with allowed(repo) as view:
                found=symbols(view.db,arg,limit=20)
                if len(found)>1:
                    raise ValueError('심볼 후보를 구분하세요. '+', '.join(r['qualified'] for r in found))
            x.symbols=[arg]
        elif mode=='dir' and arg:
            x.directory=safe_relative(arg.rstrip('/'))
        elif mode!='project':
            raise ValueError('리뷰 대상 형식 오류')
        if mode in ('dir','project'):
            with allowed(repo) as view:
                x.files=[p for p in view.tree() if x.matches(p) and view.body(p)]
            if not x.files:
                raise ValueError('허용된 파일 없음')
        return x
    staged,work=versions(q)
    if staged and work or '두 변경' in q:
        x.selection='both'
    elif staged:
        x.selection='staged'
    elif work:
        x.selection='unstaged'
    elif re.search('현재 변경|변경 사항|변경사항|이번 변경|변경만|변경된 부분|영향을 주는 변경',q):
        x.selection='all'
    elif x.follow:
        x.selection=s.scope
    constraints=paths(q)
    x.exclude,x.references,x.forbidden=constraints.exclude,constraints.reference,constraints.forbid
    x.files=list(dict.fromkeys(constraints.include+constraints.reference))
    if constraints.conflict:
        raise ValueError('같은 파일의 포함과 금지가 충돌합니다. 대상을 구분하세요.')
    x.ranges=constraints.ranges
    if constraints.blocked_ranges:
        raise ValueError('리뷰할 행 범위를 포함 조건으로 지정하세요.')
    if len(constraints.directories)>1:
        raise ValueError('디렉터리를 하나씩 지정하세요.')
    if constraints.directories:
        x.directory=constraints.directories[0]
    if constraints.denied_dirs:
        x.denied_dirs=constraints.denied_dirs
        x.exclude.extend(p for p in repo.tree() if any(p.startswith(d+'/') for d in x.denied_dirs))
        if not x.exclude:
            raise ValueError('제외 디렉터리를 확인하지 못했습니다.')
    match=re.search(r'([a-zA-Z_]\w*?(?:\.[a-zA-Z_]\w*)*)\s*(?:\(\))?\s*(?:함수|클래스|메서드)',q)
    if match:
        x.symbols=[match[1]]
    if not x.selection and not x.files and not x.symbols and not x.exclude:
        with allowed(repo) as view:
            x.symbols=[w for w in re.findall('[a-zA-Z_][a-zA-Z_.0-9]*',q) if symbols(view.db,w,limit=1)]
    if x.selection and '방금 확인한 파일' in q and work and x.compare and s.scope=='staged':
        x.selection='both'
    if not x.files and ('이 파일' in q or '방금 확인한 파일' in q):
        x.files=s.files[:1]
        if not x.files:
            raise ValueError('먼저 대상 파일을 선택하세요.')
    if ('함수' in q or '클래스' in q) and not x.symbols and (x.follow or '특정' in q):
        if s.symbol and (s.scope==x.selection or x.selection=='all'):
            x.symbols=[s.symbol]
        elif x.selection or '특정' in q:
            raise ValueError('현재 버전의 대상 심볼을 지정하세요.')
    if x.selection and x.follow and s.scope!=x.selection and ('그 함수' in q or '그 클래스' in q):
        raise ValueError('버전 변경 시 심볼을 명시하세요.')
    x.affected=bool(x.symbols and '영향을 주는 변경' in q)
    if '이 파일' in q and re.search(NEG,q):
        x.ranges=[]
        if not x.files:
            raise ValueError('제외할 파일을 지정하세요.')
        x.exclude,x.files=x.files,[]
    if not x.files and not x.directory and not x.exclude and not x.symbols and x.follow and s.scope==x.selection:
        x.files=list(s.targets if x.selection else s.files[:3])
        x.symbols=[s.symbol] if s.symbol else []
        x.directory=s.directory
        x.ranges=s.ranges
        x.exclude=s.exclude
    if x.exclude and not set(x.exclude)<=set(repo.tree()):
        raise ValueError('제외할 파일이 없습니다.')
    if not x.selection:
        with allowed(repo) as view:
            if x.symbols:
                for name in x.symbols:
                    found=[r for r in symbols(view.db,name,limit=50) if x.matches(r['path'])]
                    if len(found)>1:
                        raise ValueError('심볼 후보를 구분하세요. '+', '.join(r['qualified'] for r in found[:10]))
                    if x.files and not found:
                        raise ValueError('요청 파일에 심볼이 없습니다.')
                if x.files:
                    x.symbols=[next(r['qualified'] for r in symbols(view.db,n,limit=100) if x.matches(r['path'])) for n in x.symbols]
            if x.directory or x.exclude:
                x.files=[p for p in view.tree() if x.matches(p) and view.body(p)]
                if not x.files:
                    raise ValueError('해당 범위에 허용 파일 없음')
            if not x.files and not x.symbols and ('구조' in q or '진입점' in q):
                x.files=view.overview()['entry'][:3]
    return x
