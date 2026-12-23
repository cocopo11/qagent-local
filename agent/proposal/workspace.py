"""WORKTREE 기준 텍스트 편집. 파일 시스템에 쓰는 경로는 제공하지 않는다."""
from dataclasses import dataclass
from difflib import unified_diff
import re
from agent.repository.parser import PythonFacts
from agent.repository.explorer import text_reason
from agent.terminal.session import signature
from .authority import structural
from .plan import permitted,checksum


def check(repo,plan):
    plan.authority.verify(plan)
    repo.update(verify=True)
    if repo.id!=plan.project or signature(repo)!=plan.stamp:
        raise ValueError('오래된 제안 · 현재 작업 트리에서 다시 계획하세요.')
    for p,h in plan.targets.items():
        if p in plan.forbidden or checksum(repo,p)!=h:
            raise ValueError('변경 금지 또는 원본 해시 불일치')
        permitted(repo,p,h is None)


def bounds(repo,p,body,name):
    if not name:
        return 0,len(body)
    matches=[s for s in PythonFacts(repo.id,p,body).symbols if s['qualified']==name]
    if len(matches)!=1:
        raise ValueError('선언을 유일하게 식별할 수 없습니다.')
    lines=body.splitlines(True)
    return tuple(sum(map(len,lines[:i])) for i in (matches[0]['start']-1,matches[0]['end']))


def position(text,index):
    return [text.count('\n',0,index)+1,index-text.rfind('\n',0,index)-1]


def locate(repo,plan,p,edits):
    check(repo,plan)
    rule=plan.authority.rule(p)
    if p not in plan.targets or p in plan.forbidden:
        raise ValueError('허용되지 않은 변경 대상')
    h=plan.targets[p]
    permitted(repo,p,h is None)
    if h!=checksum(repo,p):
        raise ValueError('기준 해시 불일치')
    if type(edits)!=list or not 1<=len(edits)<=8:
        raise ValueError('변경 개수 오류')
    body=repo.body(p) if h else ''
    symbol=plan.focus.get(p)
    lo,hi=bounds(repo,p,body,symbol)
    if rule.section=='데코레이터':
        lo=rule.windows[0][0]
    operations=[]
    for e in edits:
        if type(e)!=dict or set(e)!={'op','old','new','reason'} or not all(type(x)==str for x in e.values()):
            raise ValueError('변경 필드 오류')
        op=e['op']
        old,new=e['old'],e['new']
        if op=='delete_range' and not plan.authority.delete:
            raise ValueError('구간 삭제 금지')
        if op not in ('create','insert','replace','delete_range') or not e['reason'].strip():
            raise ValueError('변경 유형 또는 목적 오류')
        if (op=='create')!=(h is None):
            raise ValueError('새 파일과 기존 파일 구분 오류')
        if (op=='delete_range' and new) or (op!='delete_range' and not new.strip()) or '```' in new:
            raise ValueError('비어 있거나 미완성인 변경')
        if op=='create' and (old or len(edits)>1):
            raise ValueError('잘못된 새 파일 요청')
        if op in ('replace','delete_range') and not old.strip():
            raise ValueError('기준 원문 누락')
        if '\r\n' in body and '\n' not in body.replace('\r\n',''):
            new=new.replace('\r\n','\n').replace('\n','\r\n')
            old=old.replace('\r\n','\n').replace('\n','\r\n')
        if old:
            matches=[]
            a=body.find(old,lo,hi)
            while a>=0 and len(matches)<2:
                if rule.accepts(a,a+len(old)):
                    matches.append(a)
                a=body.find(old,a+1,hi)
            if len(matches)>1:
                raise ValueError('기준 원문 중복 · 주변 행을 포함하세요.')
            if not matches:
                if old in body:
                    raise ValueError('허용 범위 밖 원문')
                raise ValueError('기준 원문 불일치 · 공백과 들여쓰기를 확인하세요.')
            a=matches[0]
            b=a+len(old)
            if op=='insert':
                a=b
        else:
            a=b=hi
        if not rule.accepts(a,b):
            raise ValueError('허용 문자 범위 밖')
        if not 0<=lo<=a<=b<=hi or body[a:b]==new:
            raise ValueError('범위 밖이거나 동일한 변경')
        if any((a<x['end'] and b>x['start']) or a==x['start'] for x in operations):
            raise ValueError('편집 위치 중첩')
        operations.append(dict(op=op,path=p,base=h,symbol=symbol,start=a,end=b,begin=position(body,a),
                         finish=position(body,b),old=body[a:b],anchor=old,new=new,reason=e['reason']))
    return operations


def virtual(repo,plan,operations):
    check(repo,plan)
    if not operations:
        raise ValueError('변경이 없습니다.')
    sources={}
    for path in dict.fromkeys(e['path'] for e in operations):
        edits=[e for e in operations if e['path']==path]
        # 저장된 오프셋도 다시 원문과 대조한다.
        raw=[dict(op=e['op'],old=e['anchor'],new=e['new'],reason=e['reason']) for e in edits]
        if locate(repo,plan,path,raw)!=edits:
            raise ValueError('기준 위치 또는 원문 불일치')
        source=repo.body(path) if plan.targets[path] else ''
        for e in sorted(edits,key=lambda r:-r['start']):
            source=source[:e['start']]+e['new']+source[e['end']:]
        if not source.strip() or len(source.encode())>repo.limits.max_bytes or text_reason(source.encode())[1]:
            raise ValueError('빈 파일, 보호 자료 또는 크기 제한')
        if plan.focus.get(path) and plan.authority.rule(path).section!='데코레이터':
            # 치환 텍스트가 들여쓰기를 벗어나 형제 선언을 추가하지 못하게 한다.
            a,b=bounds(repo,path,source,plan.focus[path])
            old=repo.body(path)
            x,y=bounds(repo,path,old,plan.focus[path])
            if source[:a]!=old[:x] or source[b:].strip()!=old[y:].strip():
                raise ValueError('선언 외부로 확장된 변경')
        structural(plan.authority.rule(path),repo.body(path) if plan.targets[path] else '',source,edits)
        sources[path]=source
    return sources


def patch(path,old,new,before='WORKTREE',after='PROPOSAL'):
    lines=list(unified_diff(old.splitlines(True),new.splitlines(True),before+'/'+path,after+'/'+path))
    return ''.join(s if s.endswith('\n') else s+'\n\\ No newline at end of file\n' for s in lines)


@dataclass
class Version:
    id:str
    number:int
    plan:object
    ops:list
    original:dict
    files:dict
    validation:dict
    parent:str=''
    rejected:bool=False

    @property
    def label(self):
        return f'{self.id} v{self.number}'

    def show(self,path='',part=0,prev=None,mode='diff'):
        base=prev.files if prev else {}
        names=list(dict.fromkeys([*self.files,*base]))
        if path and path not in names:
            raise ValueError('변경 대상에 없는 파일')
        blocks=[]
        summary=[self.label+(' · 거절 또는 검증 실패' if self.rejected else ' · 가상 제안')+' · 미적용']
        plus=minus=0
        for p in names:
            if path and path!=p:
                continue
            old=base.get(p,self.original.get(p,''))
            new=self.files.get(p,prev.original.get(p,'') if prev else '')
            diff=patch(p,old,new,prev.label if prev else 'WORKTREE',self.label)
            if not diff:
                continue
            lines=diff.splitlines()[2:]
            a=sum(x.startswith('+') for x in lines)
            d=sum(x.startswith('-') for x in lines)
            plus+=a
            minus+=d
            reasons=list(dict.fromkeys(x['reason'] for x in self.ops if x['path']==p))
            summary.append(f"{'M' if p in base or self.plan.targets.get(p) else 'A'} {p} +{a} -{d} · "+' / '.join(reasons))
            if part:
                chunks=re.split(r'(?m)(?=^@@ )',diff)
                if not path or not 1<=part<len(chunks):
                    raise ValueError('파일과 유효한 Diff 구간 번호를 지정하세요.')
                diff=chunks[0]+chunks[part]
            blocks.append({'before':p+' 변경 전\n'+old,'after':p+' 변경 후\n'+new}.get(mode,diff))
        summary.append(f'{len(blocks)}개 파일 · +{plus} -{minus} · '+self.validation['status']+' · 기능 미검증')
        summary.extend(self.validation['new']+self.validation['warnings']+self.validation.get('expectations',[]))
        return '\n'.join(summary+blocks)
