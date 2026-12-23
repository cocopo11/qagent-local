"""터미널과 같은 분석, 권한, 검증 및 트랜잭션을 사용하는 구조화된 진입점."""
from copy import copy, deepcopy
from dataclasses import replace
from difflib import unified_diff
from functools import partial
from pathlib import Path
import re
import time

from agent.apply import controller
from agent.apply.files import filesystem,walk
from agent.apply.transaction import require
from agent.proposal.plan import make_plan
from agent.proposal.service import Proposals
from agent.repository.explorer import project_root,repository_id,safe_relative
from agent.repository.index import Repository
from agent.repository.search import search
from agent.repository.graph import references
from agent.terminal.cli import limits
from agent.terminal.engine import run_batch
from agent.terminal.grounding import observations
from agent.terminal.scope import Scope
from agent.terminal.session import Session,signature
from agent.terminal.tools import allowed,guard,material,own,protected,validate
from agent.terminal.constraints import paths as constraints
from agent.repository.git import git_info
from agent.verification import session as verification
from . import editor, models
from .patches import check_patch


def project_path(value):
    if re.match(r'^[a-zA-Z]:[\\/]',value):
        value='/mnt/'+value[0].lower()+'/'+value[3:].replace('\\','/')
    path=Path(value)
    require(path.is_absolute() and '..' not in path.parts and path!=Path('/'),'실제 프로젝트 절대 경로 필요')
    require(project_root(path)==path,'상위 프로젝트가 감지되었습니다. 프로젝트 루트를 직접 여세요.')
    return path


def summary(v):
    rows=[]
    for p,new in v.files.items():
        diff=list(unified_diff(v.original[p].splitlines(True),new.splitlines(True)))[2:]
        rows.append(dict(path=p,added=sum(s.startswith('+') for s in diff),deleted=sum(s.startswith('-') for s in diff),
                         before=v.plan.targets[p],reasons=[o['reason'] for o in v.ops if o['path']==p]))
    return dict(id=v.id,version=v.number,label=v.label,files=rows,purpose=v.plan.request,
                static=v.validation['status'],warnings=v.validation['warnings']+v.validation.get('expectations',[]),rejected=v.rejected)


def test_status(r):
    if not r:
        return '미실행'
    if r['state']=='done':
        if verification.failed(r):
            return '실패'
        return '성공' if verification.passed(r) else '검증 미완료'
    return {'timeout':'시간 초과','empty':'테스트 미발견','cancel':'사용자 취소','unsupported':'검증 미지원',
            'incomplete':'검증 미지원','guard':'검증 미지원','blocked':'격리 차단','syntax':'구문 오류'}.get(r['state'],'환경 오류')


class Service:
    def __init__(self,root,models_api=models):
        self.root=project_path(root)
        self.project=repository_id(self.root)
        self.models=models_api
        self.repo=None
        self.instance=None
        self.reviews={}
        self.runs={}
        self.trials={}
        self.proposals=Proposals()
        self.explanations={}

    def close(self):
        if getattr(self.models,'managed',None):
            self.models.managed.stop()
        if self.repo:
            self.repo.db.close()
            self.repo=None

    def refresh(self,task):
        self.repo.update(verify=True,check_cancel=task.check)
        stamp=signature(self.repo)
        if getattr(self,'session',None) is None or stamp!=self.session.stamp:
            self.session=Session(self.project,stamp)
            self.reviews.clear()

    def ready(self):
        row=self.models.state()
        if row.get('execution_allowed') is False and not row.get('fixture'):
            raise ValueError(row['execution_reason'])
        require(row['ready'] or row.get('can_request'),'모델 로딩 중' if row.get('loading') else '서버 연결 없음 · 모델 상태에서 시작하세요.')
        self.bind(row)
        return dict(row,length=row.get('budget',row['length']))

    def bind(self,row):
        instance=row.get('instance')
        if self.instance and instance!=self.instance:
            self.session=Session(self.project,signature(self.repo))
            self.runs.clear()
            self.trials.clear()
            self.reviews.clear()
        self.instance=instance

    def link_stamp(self):
        from agent.providers import Provider
        if isinstance(self.models,Provider):
            return self.models.instance+'.'+self.session.stamp
        return self.session.stamp

    def status(self):
        with walk(self.root) as fd:
            ext4=filesystem(fd)==0xef53
        return dict(root=str(self.root),files=len(self.repo.tree()),partial=self.repo.scan.truncated,
                    mode='ext4' if ext4 else 'patch',buffer=not ext4 and editor.windows_drive(self.root),
                    stamp=self.link_stamp())

    def targets(self,p):
        files=p.get('files',[])
        require(type(files) is list and len(files)<=10,'파일 최대 10개')
        with allowed(self.repo) as view:
            for path in files:
                require(safe_relative(path) in view.tree(),'현재 색인에 없는 파일 또는 보호 경로')
        ranges=[]
        if p.get('range'):
            a,b=p['range']
            require(len(files)==1 and type(a)==type(b)==int and 1<=a<=b<=len(self.repo.body(files[0]).splitlines()),
                    '선택 범위를 다시 확인하세요.')
            ranges=[(files[0],a,b)]
        return list(dict.fromkeys(files)),ranges

    def version(self,p):
        key,number=p.get('id'),p.get('version')
        require(isinstance(key,str) and re.fullmatch(r'P\d+',key) and type(number) is int and number>0,'제안 ID와 버전 필요')
        return self.proposals.get(key,number)

    def ask(self,task,p,q,review):
        state=self.ready()
        files,ranges=self.targets(p)
        area=p.get('git','')
        require(area in ('','staged','unstaged','all'),'변경 영역 확인')
        limits_q=constraints(q)
        require(not limits_q.conflict and not limits_q.blocked_ranges,'검토 범위를 명확하게 지정하세요.')
        if set(files).intersection(limits_q.exclude):
            raise ValueError('선택 파일이 제외 조건과 충돌합니다.')
        if not files and not area:
            files=limits_q.include
            ranges=limits_q.ranges
        scope=Scope(self.project,review=review,selection=area,files=files,ranges=ranges,
                    exclude=limits_q.exclude,denied_dirs=limits_q.denied_dirs,deep=review)
        s=deepcopy(self.session)
        s.switch(area)
        s.targets,s.ranges,s.exclude=files,ranges,scope.exclude
        length=state['length']
        limit=limits(q,review,length)
        if state.get('endpoint') and review:
            limit=min(limit,length//4)
        started=time.monotonic()
        used=0
        answers,findings,proofs,missing=[],[],[],[]
        refuted=[]
        seen_claims=set()
        complete=False
        remaining=set()
        for batch in range(1,17):
            task.check()
            c=material(self.repo,q,length,limit,scope=scope,batch=batch,overhead=min(1100,length//3))
            book=c['book']
            omitted={tuple(r.get(k) for k in ('path','version','start','end','column','end_column','part','hunk'))
                     for r in c['omitted_ranges']}
            remaining=omitted if batch==1 else remaining.intersection(omitted)
            task.send('files',paths=list(c['files']),batch=batch,count=c['batch_count'])
            if review and not book.render():
                raise ValueError('검토할 원문이 없습니다.')
            row=run_batch(self.repo,scope,q,book,length,limit,history=s.past(),search=not (files or area) and batch==1 and (not state.get('endpoint') or state['capabilities']['schema']),
                          generate=partial(self.models.generate,task,self.instance),emit=task.tool,
                          deadline=started+300,remaining=160000-used,
                          observations=observations(self,scope) if review else ())
            used+=row['used']
            if not review:
                answers.append(row['answer'])
                from agent.evidence13 import citations
                proofs,grounding=citations(book,row,s.stamp,files)
                complete=not c['omitted_ranges'] and row['stats'].get('stop')!='limit'
                break
            if row['issues'] is None or row['status']=='unknown':
                missing.append(batch)
            refuted.extend(row.get('refuted',()))
            for item in row['issues'] or ():
                proof=item['proof']
                if item.get('unverified') or not proof['location'] or not scope.matches(proof['path']):
                    missing.append(batch)
                    continue
                path=proof['path']
                actual=self.repo.body(path).splitlines() if path in self.repo.tree() else []
                n=proof['line']
                item['current']=0<n<=len(actual) and actual[n-1].strip()==item['code'].strip()
                key=(proof['location'],item['condition'].strip(),item['summary'].strip())
                if key not in seen_claims:
                    seen_claims.add(key)
                    findings.append(item)
            if batch>=c['batch_count']:
                complete=not (remaining or missing or c.get('missing_targets')) and (
                    not area or c.get('excluded_changes')==0 and c.get('total_hunks') is not None)
                break
        task.check()
        self.refresh(task)
        require(s.stamp==self.session.stamp,'분석 중 원문 변경 · 다시 요청하세요.')
        if review:
            self.reviews.clear()
            s.reviews(findings)
            for item in findings:
                proof=item['proof']
                self.reviews[proof['location']]=item
            verified=sum(i.get('judgment')=='verified' for i in findings)
            answers.append(f'근거 위치가 일치한 검토 후보 {len(findings)}건 · 계약 위반 확인 {verified}건 · 추가 확인 {len(findings)-verified}건 · 지적 반박 {len(refuted)}건')
            answers.extend(i['check'] for i in refuted)
        s.remember(q,'\n'.join(answers))
        self.session=s
        return dict(text='\n'.join(answers),findings=findings,refuted=refuted,links=proofs,grounding=None if review else grounding,complete=complete,tokens=used,
                    missed=sorted(set(missing)),stamp=self.link_stamp(),model=state.get('engine'))

    def propose(self,op,task,p,q):
        task.progress('변경 계획 작성 중')
        parent=None
        if op=='regenerate':
            parent=self.version(p)
            require(not parent.rejected and parent is self.proposals.get(parent.id),'최신 활성 제안 필요')
            plan=deepcopy(parent.plan)
            plan.authority=replace(plan.authority,parent=parent.plan.authority)
        else:
            files,ranges=self.targets(p)
            action=p.get('action','edit')
            if op=='plan' and action=='plan':action='edit'
            require(action in ('edit','generate','testgen','refactor'),'지원하지 않는 작업 유형')
            # 선택은 모델의 문자열에서 해석하지 않는다. 기존 CLI 권한에 교집합을 강제한다.
            prefix='\n'.join(chr(96)+path+chr(96)+(f':{ranges[0][1]}-{ranges[0][2]}' if ranges and action!='testgen' else '')
                             for path in files)
            explicit=constraints(q).include
            new=(action=='generate' and not ranges and explicit and re.search(r'새(?:로운)? (파일|모듈)',q)
                 and not set(explicit).intersection(self.repo.tree()))
            if new:
                prefix='\n'.join('`'+path+'` 참고만' for path in files)
            plan=make_plan(self.repo,self.session,(prefix+'\n'+q).strip(),action)
            if new:
                require(set(plan.targets)==set(explicit) and not any(plan.targets.values()),'지정한 새 파일만 생성할 수 있습니다.')
            elif files and action!='testgen':
                require(set(plan.targets)<=set(files),'선택 밖의 대상 · 변경할 파일을 명시적으로 추가하세요.')
                if ranges:
                    path,a,b=ranges[0]
                    rule=plan.authority.rule(path)
                    require(rule.rows and all(a<=lo<=hi<=b for lo,hi in rule.rows),'선택 범위 변경 차단')
            if action=='testgen':
                require(all(verification.protected_test(f) for f in plan.targets),'테스트 경로만 지정하세요.')
        task.send('files',paths=list(plan.targets))
        if op=='plan':
            return dict(text=plan.describe(),files=list(plan.targets))
        model=self.ready()
        draft=deepcopy(self.proposals)
        evidence=None
        if p.get('finding'):
            issue=self.reviews.get(p['finding'])
            require(issue and issue['proof']['version']=='WORKTREE' and issue['proof']['path'] in plan.targets,
                    '리뷰 근거 만료 · 원문을 다시 검토하세요.')
            evidence={k:issue[k] for k in ('code','summary','condition','impact','fix')}
        v=draft.generate(self.repo,plan,model['length'],draft.get(parent.id) if parent else None,
                         model=partial(self.models.generate,task,self.instance),emit=task.progress,review=evidence)
        task.check()
        require(not v.rejected,'정적 검사 실패 · '+str(v.validation.get('new') or v.validation.get('warnings',[]))[:300])
        self.proposals=draft
        task.send('proposal',proposal=summary(v))
        return dict(proposal=summary(v),text=plan.describe())

    def verify(self,task,p,fix):
        v=self.version(p) if p.get('id') or fix else None
        attempts=p.get('attempts',2) if fix else 0
        if fix:
            require(type(attempts) is int and 1<=attempts<=3,'수정 한도 1~3회')
            self.ready()
        def say(text):
            task.send('test',text=text.split('\n')[0][:220])
        session=copy(self)
        session.runs=self.runs.copy()
        session.trials=self.trials.copy()
        if fix:
            session.proposals=deepcopy(self.proposals)
            v=session.proposals.get(v.id,v.number)
        record=verification.run(session,v,attempts,say,model=partial(self.models.generate,task,self.instance),
                                cancel=task.cancel.is_set)
        task.check()
        self.runs,self.trials,self.proposals=session.runs,session.trials,session.proposals
        selected=self.proposals.get(v.id) if v and fix else v
        details={}
        for key in ('baseline','initial','final','supplement'):
            r=record.get(key)
            if r:
                details[key]=dict(status=test_status(r),count=r['total'],counts=r['counts'],
                                  message=r['message'],failures=[dict(test=t['name'],**t['issue']) for t in verification.errors(r)],
                                  problems=r.get('problems',[]))
        return dict(run=record['id'],results=details,delta=record.get('delta'),reason=record['reason'],
                    verified=record['verified'],unverified=record['unverified'],elapsed=record['elapsed'],
                    attempts=[dict(number=r['number'],adopted=r['adopted'],analysis=r['analysis']) for r in record['attempts']],
                    proposal=summary(selected) if selected else None)

    def handle(self,op,p,task):
        from agent.providers import Provider,portable,remaining
        if op=='environment':
            import sys,os,shutil
            from agent.version import VERSION
            from agent.verification.sandbox import status
            try:
                probe=status()
                isolated=bool(probe['ready'])
            except (OSError,RuntimeError,ValueError):
                isolated=False
            return dict(version=VERSION,python=sys.version.split()[0],git=bool(shutil.which('git')),
                        isolated=isolated,data=str(self.repo.path.parent.parent),engine=str(Path(__file__).resolve().parents[2]))
        if op in ('localAction','catalogAction','hardware'):
            from agent.managed import handle
            require(self.repo is not None,'프로젝트 열기 필요')
            return handle(self,op,p,task)
        if op=='validateProfile':
            from agent.providers import Profile
            spec=Profile.parse(p)
            return dict(name=spec.name,length=spec.length)
        if op=='providers':
            from agent.providers import CATALOG
            return dict(models=CATALOG)
        if op=='provider':
            task.check()
            require(self.repo is not None,'프로젝트 열기 필요')
            candidate=Provider(self.root,p)
            previous=getattr(self.models,'managed',None)
            if candidate.spec.name in ('cpu','gpu'):
                from agent.managed import Managed
                if previous and candidate.spec==self.models.spec:
                    candidate.managed=previous
                else:
                    candidate.managed=Managed()
            if previous and previous is not candidate.managed:
                previous.stop()
            self.models=candidate
            self.instance=None
            self.explanations.clear()
            self.session=Session(self.project,signature(self.repo))
            self.reviews.clear()
            self.runs.clear()
            self.trials.clear()
            serial=self.proposals.counter
            self.proposals=Proposals()
            self.proposals.counter=serial
            return candidate.profile()
        budget_token=remaining.set(160000)
        token=portable.set(isinstance(self.models,Provider) and
                           self.models.spec.name not in ('llama','qlora-a','qlora-b'))
        try:
            return self._handle(op,p,task)
        finally:
            portable.reset(token)
            remaining.reset(budget_token)

    def _handle(self,op,p,task):
        task.check()
        if op=='open':
            require(self.repo is None,'이미 열린 세션')
            self.repo=Repository(self.root)
            require(self.repo.id==self.project,'프로젝트 변경')
            task.progress('프로젝트 구조 분석 중')
            self.refresh(task)
            return self.status()
        require(self.repo is not None,'프로젝트를 먼저 여세요.')
        if op=='close':
            self.close()
            return {}
        if op in ('model','switch'):
            row=self.models.profile() if op=='model' else self.models.switch(p['engine'],task.progress,task.cancel.is_set)
            self.bind(row)
            return row
        if op in ('status','index','files','select','memory','ask','review','plan','propose','regenerate','search','callers','test','fix','diagnose','locate','whyGit','why','whyLocate'):
            task.progress('색인과 Git 상태 확인 중')
            self.refresh(task)
            task.check()
        if op in ('status','index'):
            return self.status()
        if op=='whyGit':
            area=p.get('git')
            require(area in ('staged','unstaged'),'Git 영역 확인')
            snaps={'protected':protected if own(self.repo) else None}
            data=git_info(self.repo,True,selection=area,limit=200,snapshots=snaps)
            return dict(files=[d['path'] for d in data['diff'] if d['area']==area and not d.get('old_path')])
        if op in ('why','whyLocate'):
            from agent.why import explain
            return explain(self,task,op,p)
        if op=='memory':
            return editor.memory(self,p)
        if op=='buffer':
            return editor.buffer(self,self.version(p),p['doc'],task)
        if op=='files':
            with allowed(self.repo) as view:
                return dict(files=view.tree())
        if op=='select':
            files,_=self.targets(p)
            require(len(files)==1,'파일 한 개를 선택하세요.')
            return dict(symbols=[dict(r) for r in self.repo.db.execute(
                "SELECT qualified,kind,start,end FROM symbols WHERE path=? AND kind IN ('function','method','class') ORDER BY start",files)])
        if op in ('search','callers'):
            _,arg=validate(dict(tool=op,arg=p['text']))
            with allowed(self.repo) as view:
                hits=(search(view,arg,'literal',20)['hits'] if op=='search' else references(view.db,arg,'call',20))
                locations=[dict(path=x['path'],version='WORKTREE',line=x['line'],
                    excerpt=x.get('excerpt',x.get('caller',''))[:200]) for x in hits if x.get('line')]
            prefix='호출 후보' if op=='callers' else '검색 결과'
            return dict(text=f'{prefix} {len(locations)}건 · 최대 20건',links=locations,stamp=self.link_stamp())
        if op=='locate':
            if p.get('version') in ('HEAD','INDEX'):
                path=safe_relative(p['files'][0])
                version,line=p['version'],p['line']
                require(self.link_stamp()==p['stamp'] and f'[{path}@{version} L{line}]' in self.reviews,
                        'Git 검토 결과 만료')
                snaps={'protected':protected if own(self.repo) else None}
                state=git_info(self.repo,True,selection='all',limit=self.repo.limits.max_files*3,snapshots=snaps)
                for row in state['diff']:
                    for side,key in enumerate(('before','after')):
                        origin=row.get('old_path',row['path']) if not side else row['path']
                        if origin==path and row[key]==version:
                            return dict(path=path,line=line,body=snaps[row['area'],row['path']][side])
                raise ValueError('Git 원문이 변경되었습니다.')
            files,_=self.targets(p)
            require(len(files)==1 and p['stamp']==self.link_stamp(),'검토 결과가 만료되었습니다.')
            require(1<=p['line']<=len(self.repo.body(files[0]).splitlines()),'행 범위 확인')
            return dict(path=files[0],line=p['line'])
        if op in ('ask','review','plan','propose','regenerate'):
            q=guard(p.get('text','')).strip()
            require(op=='regenerate' or 0<len(q)<=10000,'요청 내용을 확인하세요.')
            if op in ('ask','review'):
                return self.ask(task,p,q,op=='review')
            return self.propose(op,task,p,q)
        if op=='versions':
            return dict(versions=[summary(v) for group in self.proposals.all.values() for v in group])
        if op in ('diff','reject','apply','check','patch'):
            v=self.version(p)
            if op=='diff':
                path=p['path']
                require(path in v.files,'대상 파일이 아닙니다.')
                previous=p.get('previous',False)
                require(not previous or v.number>1,'이전 버전 없음')
                before=self.proposals.get(v.id,v.number-1).files if previous else v.original
                return dict(before=before.get(path,''),after=v.files[path],path=path)
            if op=='reject':
                require(self.proposals.get(v.id) is v,'최신 제안을 선택하세요.')
                v.rejected=True
                return summary(v)
            if op=='patch' or op=='check' and self.status()['mode']=='patch':
                data=check_patch(self,v)
                if op=='check':
                    del data['patch']
                return data
            arg=f'{v.label}'+(' --check' if op=='check' else '')
        elif op=='diagnose':
            from agent.verification.cli import explain_failure
            self.ready()
            record=self.runs.get(p['run'])
            require(record,'검사 기록이 없거나 만료되었습니다.')
            task.progress('실패 원인 분석 중')
            lines=[]
            explain_failure(self,record,lines.append,model=partial(self.models.generate,task,self.instance))
            return dict(text='\n'.join(lines))
        elif op in ('test','fix'):
            return self.verify(task,p,op=='fix')
        elif op in ('history','pending'):
            arg='' if op=='history' else 'status'
        elif op in ('undo','recover'):
            arg=p['operation']
            require(re.fullmatch('A[0-9]+',arg),'작업 번호 확인')
        else:
            raise ValueError('지원하지 않는 작업')
        lines=[]
        task.progress('원본·권한·백업 조건 검사 중')
        controller.command(self,{'check':'apply','pending':'recover'}.get(op,op),arg,lines.append,approve=task.approve)
        return dict(text='\n'.join(lines) if op in ('check','history','pending') else lines[-1])
