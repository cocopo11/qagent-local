"""프로젝트별 대화. 명시적 저장 시에만 코드 블록을 제거한 요약을 남긴다."""
from dataclasses import dataclass,field,asdict
from hashlib import sha256
import json
import os
import re
import stat
import uuid
from agent.repository.explorer import SECRET
from .tools import changes,compact


def signature(repo):
    rows=list(map(tuple,repo.db.execute('SELECT path,hash FROM files ORDER BY path')))
    git=changes(repo,diff=True)
    return sha256(compact([rows,git.get('branch'),git.get('diff')]).encode()).hexdigest()


def summary(text):
    text=re.sub(r'\[F\d+(?::L\d+)?\|[^\n]+','[인용 생략]',text)
    text=re.sub(r'```.*?(?:```|\Z)','[코드 생략]',text,flags=re.S)
    text=re.sub(r'`[^`\n]+`','[인라인 코드]',text)
    text=' '.join(x for x in text.splitlines() if not re.search(r'^\s*(?:class |def |import |from |return |[+\-]|L\d+ \|)',x))
    return '[보호]' if SECRET.search(text) else text[:480]


@dataclass
class Session:
    project:str
    stamp:str
    history:list=field(default_factory=list)
    files:list=field(default_factory=list)
    symbol:str=''
    scope:str=''
    problems:list=field(default_factory=list)
    modules:list=field(default_factory=list)

    targets:list=field(default_factory=list)
    directory:str=''
    exclude:list=field(default_factory=list)
    ranges:list=field(default_factory=list)
    previous:list=field(default_factory=list)
    last:list=field(default_factory=list)
    serial:int=0
    focus:list=field(default_factory=list)
    listing:list=field(default_factory=list)

    def versions(self):
        return {'staged':['HEAD','INDEX'],'unstaged':['INDEX','WORKTREE'],
                'both':['HEAD','INDEX','WORKTREE'],'all':['HEAD','INDEX','WORKTREE']}.get(self.scope,['WORKTREE'])

    def switch(self,scope):
        if self.scope!=scope:
            self.scope=scope
            self.files=[]
            self.focus=[]
            self.listing=[]
            self.symbol=self.directory=''
            self.problems=[]
            self.previous=[]
            self.last=[]
            self.modules=[]
            self.targets=[]
            self.exclude=[]
            self.ranges=[]

    def remember(self,q,answer):
        record=dict(focus=self.focus,targets=self.targets,directory=self.directory,ranges=self.ranges,exclude=self.exclude,project=self.project,stamp=self.stamp,scope=self.scope,versions=self.versions(),q=q,a=answer)
        self.history=(self.history+[record])[-16:]

    def reviews(self,items):
        self.previous=self.problems
        self.last=[]
        self.serial+=1
        rank={'Critical':0,'Major':1,'Minor':2,'Suggestion':3}
        ordered=sorted(items,key=lambda x:rank[x['severity']])
        self.problems=[]
        for i,x in enumerate(ordered,1):
            uid=f'R{self.serial}-{i}'
            self.problems.append(uid+' '+(x['proof']['location'] or '미확인')+' '+x['summary']+' '+x['condition']+' '+x['fix'])
        return list(zip(self.problems,ordered))

    def follow(self,q):
        if '번째' in q or '마지막' in q or '그 모듈' in q:
            if ('모듈' in q or '파일' in q) and '문제' not in q:
                values=self.modules if '모듈' in q else self.listing or self.files
                self.files=select(q,values)
                self.symbol=''
        if any(k in q for k in ('문제','수정 방향','수정된','그 입력','그 원인','그 이유','그 항목','코드 예시')) or re.search(r'R\d+-\d+',q):
            values=self.previous if '이전 리뷰' in q else self.problems
            ids=re.findall(r'R\d+-\d+',q)
            if ids:
                table={x.split()[0]:x for x in self.previous+self.problems}
                if any(k not in table for k in ids):
                    raise ValueError('존재하지 않는 리뷰 ID')
                self.last=[table[k] for k in ids]
            elif values or '번째' in q or '마지막 문제' in q:
                paths=re.findall(r'[\w./-]+\.py',q)
                if paths:
                    values=[x for x in values if any('['+p+'@' in x for p in paths)]
                if self.last and not paths and re.search('그 문제|그 원인|그 이유|그 항목|수정 방향|수정된',q) and not re.search('번째|마지막|가장|이전 리뷰',q):
                    return q+'\n이전 검토 항목 '+'\n'.join(self.last)
                self.last=select(q,values,all_default=bool(paths))
            else:
                return q
            return q+'\n이전 검토 항목 '+'\n'.join(self.last)
        return q

    def past(self):
        rows=[r for r in self.history if isinstance(r,dict) and r.get('project')==self.project and
              r.get('stamp')==self.stamp and r.get('scope')==self.scope and r.get('versions')==self.versions() and
              r.get('focus')==self.focus and r.get('targets')==self.targets and r.get('directory')==self.directory and
              r.get('ranges')==self.ranges and r.get('exclude')==self.exclude]
        return '\n'.join('이전 질문 '+r['q'][:420]+'\n이전 답변 '+summary(r['a']) for r in reversed(rows[-6:]))

    def save(self,repo):
        payload=asdict(self)
        payload['history']=[dict(r,q=summary(r['q']),a=summary(r['a'])) for r in self.history[-6:]]
        for key in ('problems','previous','last'):
            payload[key]=[summary(s) for s in payload[key]]
        raw=compact(payload)
        if len(raw.encode())>100000:
            raise ValueError('저장 한도를 초과했습니다.')
        if SECRET.search(raw):
            raise ValueError('민감 정보가 있어 저장하지 않았습니다.')
        key=uuid.uuid4().hex[:16]
        path=session_path(repo,key)
        with os.fdopen(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),'w') as f:
            f.write(raw)
        return key


def session_path(repo,key):
    if not re.fullmatch('[0-9a-f]{16}',key):
        raise ValueError('세션 ID 형식 오류')
    return repo.path.parent/f'session-{key}.json'


def restore(repo,key):
    path=session_path(repo,key)
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'r') as f:
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink!=1 or st.st_mode&0o077 or st.st_size>100000:
            raise ValueError('세션 권한 또는 크기 오류')
        data=json.load(f)
    if data.get('project')!=repo.id:
        raise ValueError('다른 프로젝트의 세션입니다.')
    if any(not isinstance(r,dict) for r in data.get('history',())):
        return Session(repo.id,data['stamp'])
    return Session(**data)


def select(q,values,all_default=False):
    words='첫 두 세 네 다섯 여섯 일곱 여덟 아홉 열'.split()
    pattern=r'(\d+|'+'|'.join(words)+r')\s*번째|(마지막|가장 심각)'
    indexes=[]
    for num,other in re.findall(pattern,q):
        if other:
            i=len(values) if other=='마지막' else 1
        else:
            i=int(num) if num.isdigit() else words.index(num)+1
        indexes.append(i)
    if not indexes and '번째' in q:
        raise ValueError('숫자로 번호를 지정하세요.')
    if not indexes and all_default and values:
        return values
    indexes=indexes or [1]
    if any(i<1 or i>len(values) for i in indexes):
        raise ValueError('해당 번호나 대상이 없습니다.')
    return [values[i-1] for i in indexes]
