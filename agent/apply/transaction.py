"""전체 준비 후 한 경로씩 교체한다. 복구도 실제 파일의 객체와 바이트를 비교한다."""
import base64
import os
from .files import parent,read,create,rename,EXCHANGE,NOREPLACE,EMPTY,digest



def require(value,message):
    if not value:
        raise ValueError(message)


def snapshot(fd,name,limit,versioned=True):
    return read(fd,name,limit,versioned=versioned)[0]


def change(fd,name,tmp,old,new):
    if old['hash'] is None:
        rename(fd,tmp,name,NOREPLACE)
    elif new['hash'] is None:
        rename(fd,name,tmp,NOREPLACE)
    else:
        rename(fd,tmp,name,EXCHANGE)
    os.fsync(fd)


def save(vault,job,state):
    job['state']=state
    vault.save(job['id'],job)


def restore(vault,job,root,limit):
    """중단 전후 같은 역교체를 두 번 실행하지 않는다."""
    if job['state'] in ('완료','복구 완료'):
        return
    def inspect(fd,name,limit):
        return snapshot(fd,name,limit,job.get('schema')==2)
    committed=job['state']=='정리 중'
    if not committed:
        save(vault,job,'복구 중')
    conflicts=[]
    for row in reversed(job['files']):
        p,tmp=row['path'],row['temp']
        old,new=row['before'],row['after']
        try:
            with parent(root,p,row['chain']) as (fd,name,_):
                current=inspect(fd,name,limit)
                other=inspect(fd,tmp,limit)
                if committed:
                    # 완료 결정 이후 임시 보관한 옛 객체만 정리한다.
                    require(other in (EMPTY,old),'기존 객체가 외부에서 변경됨')
                else:
                    # 교체 전 외부에서 경로를 차지한 경우 준비한 객체만 제거한다.
                    untouched=not row.get('swapped') and other==new and new!=EMPTY
                    if current!=old and not untouched:
                        require(current==new and other==old,'사용자 변경 또는 복구 원본 불일치')
                        change(fd,name,tmp,new,old)
                        other=inspect(fd,tmp,limit)
                        if other!=new and inspect(fd,name,limit)==old:
                            # 복구 직전 경합으로 이동한 사용자 객체도 제자리로 돌린다.
                            change(fd,name,tmp,old,new)
                            raise ValueError('복구 도중 외부 편집')
                        require(inspect(fd,name,limit)==old,'복구 후 불일치')
                    require(other in (EMPTY,new),'준비 파일 불일치')
                if other!=EMPTY:
                    require(inspect(fd,tmp,limit)==other,'임시 파일 변경')
                    os.unlink(tmp,dir_fd=fd)
                    os.fsync(fd)
        except (ValueError,OSError) as exc:
            conflicts.append(p+' · '+(str(exc) if isinstance(exc,ValueError) else '경로 또는 권한 오류'))
    job['conflicts']=conflicts
    if conflicts:
        save(vault,job,'정리 중' if committed else '충돌')
        raise ValueError('수동 확인 필요 · '+', '.join(conflicts))
    save(vault,job,'완료' if committed else '복구 완료')


def run(vault,job,root,limit,originals,outputs):
    # 저널은 게시 전에 반드시 동기화한다. 백업에는 코드가 있으므로 일반 이력과 분리한다.
    key=job['id']
    backup={p:base64.b64encode(data).decode() if data is not None else None for p,data in originals.items()}
    for row in job['files']:
        row['temp']='.qagent-'+os.urandom(16).hex()+'.tmp'
    job['state']='백업 준비'
    vault.save(key,job,True)
    vault.save(key+'.backup',backup,True)
    require(vault.load(key+'.backup')==backup,'백업 재검증 실패')
    save(vault,job,'백업 완료')
    try:
        for row in job['files']:
            p,tmp=row['path'],row['temp']
            data=outputs[p]
            if data is None:
                continue
            with parent(root,p,row['chain']) as (fd,name,_):
                new=row['after']
                save(vault,job,'준비 중')
                def record(who,extra):
                    new.update(identity=who,**extra)
                    save(vault,job,'객체 기록')
                create(fd,tmp,data,new['mode'],new['gid'],record)
                require(snapshot(fd,tmp,limit)==new,'준비 파일 검증 실패 · '+p)
                save(vault,job,'준비 중')
        save(vault,job,'적용 중')
        for row in job['files']:
            p,tmp=row['path'],row['temp']
            old,new=row['before'],row['after']
            with parent(root,p,row['chain']) as (fd,name,_):
                require(snapshot(fd,tmp,limit)==new,'준비 파일 변경 · '+p)
                require(snapshot(fd,name,limit)==old,'교체 직전 원본 충돌 · '+p)
                change(fd,name,tmp,old,new)
                # 검사 직후 외부 교체가 끼어들었으면 밀려난 객체를 버리지 않는다.
                if snapshot(fd,tmp,limit)!=old:
                    if snapshot(fd,name,limit)==new:
                        change(fd,name,tmp,new,old)
                    raise ValueError('교체 중 외부 변경 · '+p)
                require(snapshot(fd,name,limit)==new,'교체 결과 불일치 · '+p)
                row['swapped']=True
                save(vault,job,'적용 중')
        for row in job['files']:
            with parent(root,row['path'],row['chain']) as (fd,name,_):
                require(snapshot(fd,name,limit)==row['after'],'완료 전 외부 변경 · '+row['path'])
        save(vault,job,'정리 중')
    except BaseException:
        # 동기화 실패가 완료 결정 직후에 발생했을 수도 있다.
        disk=vault.load(key)
        if disk['state']=='정리 중':
            raise ValueError('교체 완료 여부 재확인 필요 · /recover '+key)
        restore(vault,job,root,limit)
        raise
    restore(vault,job,root,limit)


def backup_bytes(vault,job):
    values=vault.load(job['id']+'.backup')
    data={p:base64.b64decode(s,validate=True) if s is not None else None for p,s in values.items()}
    for row in job['files']:
        item=data[row['path']]
        require((digest(item) if item is not None else None)==row['before']['hash'],'복구 원본 해시 오류')
    return data
