"""복구 진단과 승인된 수동 종결. 불명확한 객체를 이동하거나 지우지 않는다."""
import os
from .files import parent,read
from .transaction import require,save,restore,backup_bytes


def summary(job,undone):
    key=job['id']
    state=job['state']
    if job['kind']=='undo':
        title=job['source']+' 되돌리기'
    else:
        title=', '.join(r['path']+' '+r['kind'] for r in job['files'])
        if key in undone:
            state='복원 완료 · '+undone[key]
    return f'{key} · {title} · {state}'


def history(log,op,arg,say,describe):
    records={key:log.load(key) for key in log.ids()}
    undone={job['source']:key for key,job in records.items()
            if job['kind']=='undo' and job['state']=='완료'}
    if arg:
        require(arg in records,'작업 없음')
    if not records:
        say('저장된 작업 없음')
    for key in ([arg] if arg else records):
        job=records[key]
        if op=='backups':
            if job.get('backup_error'):
                say(key+' · 백업 인증 불가 · 별도 보관 필요')
                continue
            if job.get('no_backup'):
                say(key+' · 백업 전 중단')
                continue
            backup_bytes(log,job)
            say(key+' · 인증 완료 · '+job['state'])
        else:
            say(summary(job,undone))
            if arg:
                say(describe(job))


def remaining(repo,job):
    result=[]
    for row in job['files']:
        with parent(repo.root,row['path'],row['chain']) as (fd,_,_):
            try:
                os.stat(row['temp'],dir_fd=fd,follow_symlinks=False)
            except FileNotFoundError:
                continue
            result.append(row['path']+' 옆 '+row['temp'])
    return result


def manual_snapshot(repo,job):
    require(not remaining(repo,job),'남은 준비 파일을 먼저 확인하고 안전한 별도 위치에 보관하세요.')
    states={}
    for row in job['files']:
        with parent(repo.root,row['path'],row['chain']) as (fd,name,_):
            states[row['path']]=read(fd,name,repo.limits.max_bytes,versioned=True)[0]
    return states


def recover(repo,log,arg,pending,say,confirm,describe):
    if arg in ('','status'):
        if not pending:
            say('미완료 작업 · 없음')
        for key in pending:
            job=log.load(key)
            say(f"{key} · {job['state']} · /recover {key} 로 복구 확인")
            if not job.get('no_backup') and (job['state']!='백업 준비' or log.raw(key+'.backup') is not None):
                try:
                    backup_bytes(log,job)
                except (ValueError,OSError):
                    say(f'백업 검증 불가 · 자동 복구 중지 · 직접 확인 후 /recover {key} --keep')
                    for item in remaining(repo,job):
                        say('별도 보관 필요 · '+item)
            for reason in job.get('conflicts',[]):
                say(reason)
            if job.get('conflicts'):
                for item in remaining(repo,job):
                    say('별도 보관 필요 · '+item)
                say(f'직접 파일 확인과 별도 보관 후 현재 상태 유지 · /recover {key} --keep')
        return
    key,_,option=arg.partition(' ')
    job=log.load(key)
    if key not in pending:
        say('이미 종료된 작업입니다.')
        return
    require(job['root']==str(repo.root),'루트 불일치')
    original=dict(job)
    if job['state']=='백업 준비' and log.raw(key+'.backup') is None:
        job['no_backup']=True
    elif not job.get('no_backup'):
        try:
            backup_bytes(log,job)
        except (ValueError,OSError):
            require(option,'백업 인증 불가 · /recover status 에서 수동 절차 확인')
            job['backup_error']=True
    text=describe(job)
    if option:
        require(job.get('conflicts') or job.get('backup_error'),'충돌이 기록된 작업만 수동 종결할 수 있습니다.')
        if job.get('backup_error'):
            text+='\n백업을 인증하지 못했습니다. 현재 파일을 직접 보관했는지 확인하세요.'
        states=manual_snapshot(repo,job)
        text+='\n수동 종결 · 부분 적용을 포함해 현재 파일 상태를 유지합니다. 자동 복원 관계가 끊어집니다.'
        for p,meta in states.items():
            text+='\n'+p+' · 현재 '+(meta['hash'] or '없음')
    else:
        text+='\n완료 결정 후에는 정리만 수행하며 그 전에는 확인된 변경을 역순으로 복원합니다.'
    say(text)
    if not confirm(job,text,say):
        say('복구 취소')
        return
    disk=log.load(key)
    require(disk==original,'일지 변경')
    if option:
        require(states==manual_snapshot(repo,job),'승인 중 파일 상태 변경')
        job['retained']=states
        save(log,job,'수동 종결')
    else:
        restore(log,job,repo.root,repo.limits.max_bytes)
    say(key+' · '+job['state'])
