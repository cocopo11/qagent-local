"""모델과 분리된 단일 승인 경계. 승인값은 터미널에서만 받는다."""
from dataclasses import asdict
from datetime import datetime,timezone
import codecs
import os
import re
import secrets
import select
import stat
import sys
import time

from agent.repository.explorer import safe_relative
from agent.proposal.plan import permitted
from agent.proposal.workspace import patch,virtual
from agent.proposal.validate import validate
from agent.terminal.tools import changes
from .files import digest,identity,lock,parent,read,room,EMPTY
from .lineage import connect
from .vault import vault,fingerprint
from .transaction import require,run,backup_bytes
from .recovery import history,recover


def stamp(repo,version,limits):
    # 게시 직후와 승인 전후에 같은 파일 객체 및 상위 경로인지 검사한다.
    objects={}
    for p in version.files:
        current=repo.root
        parts=safe_relative(p).split('/')
        for part in [None,*parts]:
            if part:
                current=current/part
            try:
                st=current.lstat()
            except FileNotFoundError:
                break
            require(not stat.S_ISLNK(st.st_mode),'심볼릭 링크 변경 감지')
            directory=stat.S_ISDIR(st.st_mode)
            objects[str(current)]=[st.st_dev,st.st_ino,st.st_mode,st.st_uid,st.st_gid,
                                   None if directory else st.st_ctime_ns]
            if directory:
                for policy in (current/'.gitignore',current/'.qagentignore'):
                    try:
                        info=policy.lstat()
                    except FileNotFoundError:
                        continue
                    objects[str(policy)]=[info.st_dev,info.st_ino,info.st_ctime_ns]
    return fingerprint([asdict(version),limits,objects])


def material(t,key,number):
    book,repo=t.proposals,t.repo
    v=book.get(key,number)
    require(v is book.get(key) and not v.rejected,'최신 활성 제안만 적용 가능')
    require(stamp(repo,v,book.limits.get(key,[]))==book.seals.get(v.label),'게시 후 원본·경로·권한 또는 제안 변경')
    files=virtual(repo,v.plan,v.ops)
    require(files==v.files and files.keys()==v.plan.targets.keys(),'제안 재구성 불일치')
    removed=set(book.get(key,v.number-1).files)-set(files) if v.number>1 else ()
    report=validate(repo,v.plan,files,removed)
    require(report==v.validation and report['parsed'] and report['status'] in ('주의','정적 통과'),'정적 검사 실패 또는 결과 변경')
    for note in report['warnings']:
        require('assertion 확인 필요' in note or '테스트 메서드 확인 필요' in note,'위험 경고로 적용 차단 · '+note)
    return v,report


def preview(repo,vault,fd,job,targets,produce):
    originals,outputs={},{}
    rows=[]
    diffs=[]
    require(not repo.scan.truncated,'불완전한 색인')
    for p in targets:
        with parent(repo.root,p) as (folder,name,chain):
            require(chain[0]==identity(os.fstat(fd)),'프로젝트 루트 변경')
            require(not any(re.fullmatch(r'\.qagent-[a-f0-9]{32}\.tmp',s) for s in os.listdir(folder)),
                    '이전 준비 파일이 남아 있습니다. 보관소와 /recover 상태를 확인하세요.')
            before,raw=read(folder,name,repo.limits.max_bytes,versioned=True)
            permitted(repo,p,raw is None)
            data,attr=produce(p,before,raw,chain)
            after=EMPTY.copy()
            if data is not None:
                require(len(data)<=repo.limits.max_bytes,'결과 크기 초과')
                after.update(hash=digest(data),mode=attr.get('mode') or 0o600,gid=attr.get('gid',os.getegid()))
            require(before['hash']!=after['hash'],'바이트 변경 없음 · '+p)
            for content in (raw,data):
                if content is not None:
                    require(not re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028-\u202e\u2066-\u2069]',content.decode()),
                            'Diff에서 안전하게 표시할 수 없는 제어 문자')
            originals[p],outputs[p]=raw,data
            rows.append(dict(path=p,chain=chain,before=before,after=after,
                             kind='추가' if raw is None else '삭제' if data is None else '수정'))
            diffs.append(patch(p,(raw or b'').decode('utf-8-sig'),(data or b'').decode('utf-8-sig'),
                               'WORKTREE',job['kind']))
    connect(vault,job,rows)
    size=sum(len(data or b'') for data in [*originals.values(),*outputs.values()])
    require(size<48*1024*1024,'단일 작업 백업 한도 초과')
    room(fd,size)
    room(vault.fd,size)
    diff=''.join(diffs)
    git=changes(repo)
    job.update(files=rows,diff_hash=digest(diff.encode()),git=fingerprint(git),
               git_state=' · '.join(f'{k} {len(git.get(k,[]))}' for k in ('staged','unstaged','untracked'))+
               ' · '+git['review_coverage'])
    job['fingerprint']=fingerprint(job)
    return job,originals,outputs,diff


def prepare(t,log,fd,op,key,number,aid,created):
    repo=t.repo
    repo.update(verify=True)
    job=dict(schema=2,id=aid,project=repo.id,root=str(repo.root),created=created,kind=op)
    if op=='apply':
        v,report=material(t,key,number)
        job.update(proposal=v.label,parent=v.parent,seal=t.proposals.seals[v.label],
                   authority=fingerprint(asdict(v.plan.authority)),static=report['status'],
                   warnings=report['warnings']+report.get('expectations',[]),purpose_hash=digest(v.plan.request.encode()))
        targets=report['order']
        for note in report['existing']:
            require(not any(note.startswith(p+' 미구현 ') for p in targets),'기존 미구현 선언 확인 필요')
        require(set(targets)==set(v.files) and len(targets)==len(v.files),'다중 파일 순서 불일치')

        def produce(p,before,raw,chain):
            require(before['hash']==v.plan.targets[p] and (raw or b'').decode('utf-8-sig')==v.original[p],
                    '원본 바이트 변경 · '+p)
            data=v.files[p].encode()
            if (raw or b'').startswith(codecs.BOM_UTF8):
                data=codecs.BOM_UTF8+data
            for b in (raw or b'',data):
                require(b'\r' not in b.replace(b'\r\n',b'') and not (b'\r\n' in b and b'\n' in b.replace(b'\r\n',b'')),
                        '혼합 줄바꿈 차단 · '+p)
            if raw and b'\n' in raw and b'\n' in data:
                require((b'\r\n' in raw)==(b'\r\n' in data),'줄바꿈 방식 변경')
            require(not data.startswith(codecs.BOM_UTF8) or (raw or b'').startswith(codecs.BOM_UTF8),'예상하지 못한 BOM')
            return data,before
    else:
        source=log.load(key)
        require(source['kind']=='apply' and source['state']=='완료' and source['root']==str(repo.root),'완료된 적용만 되돌리기 가능')
        for prior in log.ids():
            entry=log.load(prior)
            require(entry.get('source')!=key or entry['state']!='완료','이미 되돌린 작업')
        backup=backup_bytes(log,source)
        job.update(proposal=source['proposal'],source=key,static='백업 인증 · 원본 복원',warnings=[])
        targets={r['path']:r for r in reversed(source['files'])}

        def produce(p,before,raw,chain):
            row=targets[p]
            require(source.get('schema')==2,'구형 기록은 객체 생성 정보가 없어 자동 복원을 보류합니다.')
            require(row['chain']==chain,'되돌리기 충돌 · 경로 이동 · '+p)
            return backup[p],row['before']
    return preview(repo,log,fd,job,targets,produce)


def describe(job):
    out=[f"{job['id']} · {job['kind']} {job['proposal']} {job.get('source','')} · {job['created']} · {job.get('state','검사 완료')}",
         job['static']+' · 실행 및 기능 미검증 · '+job['git_state'],*job['warnings'],
         f"{len(job['files'])}개 파일 · WORKTREE 기준 · 암호화 백업 및 조건부 복구"]
    for row in job['files']:
        out.append(f"{row['kind']} {row['path']} · {row['before']['hash'] or '없음'} → {row['after']['hash'] or '없음'}")
    return '\n'.join(out+job.get('conflicts',[])+[job['fingerprint']])


def confirm(job,diff,say):
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        say('대화형 터미널에서만 승인할 수 있습니다.')
        return False
    answer='승인 '+job['id']+' '+secrets.token_hex(5)
    until=time.monotonic()+120
    while True:
        say('기본 취소 · diff 재조회 · 120초 안에 다음 문구 입력\n'+answer)
        try:
            if sys.stdin is sys.__stdin__ and os.isatty(0):
                if not select.select([0],[],[],max(0,until-time.monotonic()))[0]:
                    return False
            entered=sys.stdin.readline(128)
        except (KeyboardInterrupt,EOFError):
            return False
        if time.monotonic()>=until:
            return False
        if entered=='diff\n':
            say(diff)
        else:
            return entered==answer+'\n'


def command(t,op,arg,say,*,approve=None):
    # CLI는 항상 실제 TTY 확인을 사용한다. IDE만 별도의 신뢰된 호스트 콜백을 제공한다.
    authorize = confirm if approve is None else approve
    repo=t.repo
    pattern={'apply':r'(P\d+)(?: v([1-9]\d*))?( --check)?','undo':r'(A\d+)( --check)?',
             'recover':r'(status|A\d+(?: --keep)?)?','history':r'(A\d+)?','backups':''}
    match=re.fullmatch(pattern[op],arg)
    require(match,'작업 ID 또는 옵션을 확인하세요. /help')
    with lock(repo.root) as fd,vault(repo) as log:
        if op in ('history','backups'):
            return history(log,op,arg,say,describe)
        pending=log.pending()
        if op=='recover':
            return recover(repo,log,arg,pending,say,authorize,describe)
        require(not pending,'미완료 작업 · /recover status')
        n=max([int(p.split('.')[0][1:]) for p in os.listdir(log.fd) if re.fullmatch(r'A\d+(?:\.backup)?',p)] or [0])+1
        args=t,log,fd,op,match[1],int(match[2] or 0) if op=='apply' else 0,f'A{n:03}',datetime.now(timezone.utc).isoformat()
        job,_,_,diff=prepare(*args)
        say('프로젝트 '+str(repo.root))
        say('작업 지문과 파일별 바이트 해시 · 실제 적용 전 전체 Diff 확인')
        say(describe(job))
        say(t.proposals.get(match[1]).plan.request if op=='apply' else '적용 이전 상태로 복원')
        say('추가 %d행 · 삭제 %d행'%tuple(sum(line.startswith(sign) for line in diff.splitlines())-len(job['files']) for sign in '+-'))
        display=diff.replace('\r\n','␍\n')
        say(display)
        if arg.endswith('--check'):
            say('검사 전용 · 실제 적용 없음')
            return
        owner=t.proposals
        if not authorize(job,display,say):
            say('승인 취소 · 대상 변경 없음')
            return
        require(t.repo is repo and t.proposals is owner,'프로젝트 또는 세션 변경')
        fresh,originals,outputs,again=prepare(*args)
        require(fresh==job and again==diff and t.repo is repo and not log.pending(),'승인 대상 변경 · 다시 요청하세요.')
        job['approved_plan']=dict(fresh)
        job['approved']=datetime.now(timezone.utc).isoformat()
        run(log,job,repo.root,repo.limits.max_bytes,originals,outputs)
        # 메모리 내 검증 이력과 해당 버전의 실제 적용을 연결한다.
        for record in getattr(t,'runs',{}).values():
            if (op=='apply' and record.get('seal')==job['seal'] or
                    op=='undo' and any(e['id']==job['source'] for e in record.get('events',[]))):
                record.setdefault('events',[]).append(dict(id=job['id'],kind=op,time=job['approved']))
        say(job['id']+' '+op+' 완료 · WORKTREE만 처리')
