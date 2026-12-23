"""합성 연습과 승인된 모델을 분리한다. URL과 파일명은 내장 명세로만 정한다."""
from dataclasses import asdict
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import fcntl
import json
import os
import select
import shutil
import sys
import tempfile
import time

if __package__:
    from .model_catalog import catalog
    if (Path(__file__).parent/'asset18.py').is_file():
        from .asset18 import Asset, prefix, receive, destination
    else:
        from tools.asset18 import Asset, prefix, receive, destination
else:
    sys.path.insert(0,str(Path(__file__).resolve().parent))
    from model_catalog import catalog
    from asset18 import Asset, prefix, receive, destination

UNIT = 64*1024
RESERVE = 1024*1024
FOLDER = '.qagent-samples-19'
SAMPLES = {'draft': ('연습용 · 코드 작성', b'D', 64), 'review': ('연습용 · 코드 리뷰', b'R', 96)}


def asset(key):
    if key not in SAMPLES:
        raise ValueError('고사양 합성 파일만 선택할 수 있습니다.')
    label,seed,count = SAMPLES[key]
    return Asset('high','synthetic-'+key+'-1',UNIT*count,sha256(seed*(UNIT*count)).hexdigest())


def location(base, name=FOLDER):
    root=Path(base)
    if not root.is_absolute() or root.resolve()!=root or not root.is_dir():
        raise ValueError('저장 폴더를 다시 선택하세요.')
    folder=root/name
    if not folder.exists():
        folder.mkdir(mode=0o700)
    if folder.is_symlink() or not folder.is_dir() or folder.stat().st_uid!=os.getuid():
        raise ValueError('본인 전용 저장 폴더를 선택하세요. 링크는 사용할 수 없습니다.')
    return folder


def regular(p):
    if p.is_symlink() or p.exists() and (not p.is_file() or p.stat().st_nlink!=1):
        raise ValueError('일반 파일만 허용합니다. 연결된 파일을 확인하세요.')


def paths(folder,spec,name=None):
    dest=destination(folder,spec,name)
    items=dest,dest.with_suffix('.part'),dest.with_suffix('.json')
    for p in (*items,dest.with_suffix('.lock')):regular(p)
    return items


def inspect(folder,key):
    return dict(inspect_asset(folder,asset(key),key),label=SAMPLES[key][0])


def inspect_asset(folder,spec,key,name=None):
    dest,part,meta=paths(folder,spec,name)
    offset=0
    status='empty'
    if dest.exists():
        status='installed' if dest.stat().st_size==spec.size and prefix(dest,spec.size).hexdigest()==spec.digest else 'damaged'
        if status=='installed':offset=spec.size
    elif meta.exists() or part.exists():
        try:
            if not (part.exists() and meta.exists() and meta.stat().st_size<=4096):raise ValueError
            doc=json.loads(meta.read_bytes())
            n=doc['offset']
            if (type(n) is not int or not 0<=n<=spec.size or doc['asset']!=asdict(spec)
                    or part.stat().st_size>spec.size or prefix(part,n).hexdigest()!=doc['prefix']):raise ValueError
            offset=n
            status='paused'
        except (KeyError,TypeError,ValueError,RecursionError):
            status='damaged'
    return dict(key=key,status=status,done=offset,total=spec.size,sha256=spec.digest,
                required=spec.size-offset+RESERVE if status!='installed' else 0)


def state(folder):
    return dict(event='inventory',catalog=catalog(),simulated=True,folder=str(folder),free=shutil.disk_usage(folder).free,
                rejected=sum(1 for p in folder.glob('.rejected-*') if p.is_dir() and not p.is_symlink()),
                rows=[inspect(folder,k) for k in SAMPLES])


def isolate(folder,files):
    rejected=Path(tempfile.mkdtemp(prefix='.rejected-',dir=folder))
    moved=[]
    try:
        for src in files:
            if src.exists():
                src.rename(rejected/src.name)
                moved.append(src)
    except OSError:
        for src in reversed(moved):(rejected/src.name).rename(src)
        raise


def simulate(key,offset,control):
    spec=asset(key)
    def blocks():
        for _ in range(offset,spec.size,UNIT):
            if control() in ('pause','cancel'):
                raise InterruptedError('사용자 중단')
            yield SAMPLES[key][1]*UNIT
    return spec.revision,offset,spec.size,blocks()


def manage(base,key,action,*,control=lambda:None,emit=lambda row:None,request=None):
    spec=asset(key)
    folder=location(base)
    lock=folder/'.inventory.lock'
    regular(lock)
    with lock.open('a') as owner:
        fcntl.flock(owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if action=='status':return state(folder)
        prev=inspect(folder,key)
        dest,part,meta=paths(folder,spec)
        if action=='remove':
            if prev['status']=='damaged':isolate(folder,(dest,part,meta))
            else:
                for p in (dest,part,meta):p.unlink(missing_ok=True)
        elif action=='cancel':
            if prev['status']=='paused':
                part.unlink(missing_ok=True)
                meta.unlink(missing_ok=True)
        elif action=='verify':
            if prev['status']=='damaged':
                isolate(folder,(dest,part,meta))
                raise ValueError('손상된 합성 파일을 격리했습니다. 다시 설치하세요.')
        elif action in ('install','resume','retry'):
            if prev['status']=='damaged':
                if action!='retry':raise ValueError('손상이 감지됐습니다. 검사 후 격리하거나 재시도하세요.')
                isolate(folder,(dest,part,meta))
            if action=='resume' and prev['status']!='paused':
                raise ValueError('재개 가능한 전송 기록이 없습니다. 설치 상태를 새로 고치세요.')
            if shutil.disk_usage(folder).free<prev['required']:
                raise ValueError('저장 공간이 부족합니다. 여유 공간을 확보하거나 다른 폴더를 선택하세요.')
            started=time.monotonic()
            def progress(done,total):
                rate=(done-prev['done'])/max(.001,time.monotonic()-started)
                emit(dict(event='progress',key=key,done=done,total=total,eta=round((total-done)/rate,1)))
            try:
                receive(folder,spec,request or (lambda n:simulate(key,n,control)),progress)
            except InterruptedError:
                if control()=='cancel':
                    part.unlink(missing_ok=True)
                    meta.unlink(missing_ok=True)
                else:raise
        else:raise ValueError('지원하지 않는 작업입니다.')
        return state(folder)



def _put(path,text):
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        p=Path(tmp)/'record'
        with p.open('w') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        p.replace(path)


def _directory(root,name):
    p=root/name
    if p.is_symlink():
        raise ValueError('연결된 저장 경로')
    p.mkdir(mode=0o700,exist_ok=True)
    if not p.is_dir() or p.stat().st_uid!=os.getuid():
        raise ValueError('개인 저장 폴더 필요')
    return p


def bundle(base,manifest,action,request=None,progress=lambda done,total:None):
    """Atomic activation of a pinned set. request(file, offset) returns receive's range tuple.

    Group commit is the active fingerprint. A receipt alone never proves file integrity.
    Neither the CLI nor the Webview accepts a manifest or a transport from the project.
    """
    doc=deepcopy(manifest)
    real=doc.get('kind')=='model'
    version=doc['version']
    if real:
        from agent.pinned import PIN,validate
        from agent.execution import require_execution
        require_execution()
        pin=validate(doc)
        if pin!=PIN:
            raise ValueError('승인되지 않은 모델 명세')
    else:
        pin=catalog(doc)['fixtures'][doc['id']][version]['manifest_sha256']
    def filename(item):
        return item['name'] if real else None
    if action not in ('status','install','retry','resume','remove','cancel'):
        raise ValueError('알 수 없는 작업')
    root=_directory(location(base,'.qagent-models' if real else FOLDER),'set-'+doc['id'])
    lock=root/'.lock'
    active=root/'active'
    regular(lock)
    with lock.open('a') as owner:
        fcntl.flock(owner,fcntl.LOCK_EX|fcntl.LOCK_NB)
        regular(active)
        folder=_directory(root,version)
        record=folder/'manifest.json'
        regular(record)
        text=json.dumps(doc,sort_keys=True,separators=(',',':'))
        if record.exists():
            if record.stat().st_size!=len(text) or record.read_text()!=text:
                raise ValueError('동일 버전의 명세 변경 · 새 버전이 필요합니다.')
        elif any(folder.iterdir()):
            raise ValueError('기존 자료의 명세 누락')
        else:
            _put(record,text)
        parts=[]
        for i,item in enumerate(doc['files'],1):
            directory=folder if real else _directory(folder,str(i))
            spec=Asset('high',doc['revision'],item['size'],item['sha256'])
            parts.append((directory,spec,item))
        def inventory():
            rows=[inspect_asset(p,s,item['name'],filename(item)) for p,s,item in parts]
            done=sum(r['done'] for r in rows)
            complete=all(r['status']=='installed' for r in rows)
            selected=active.exists() and active.stat().st_size==64 and active.read_text()==pin
            status=('installed' if complete and selected else 'verified' if complete else
                    'damaged' if any(r['status']=='damaged' for r in rows) else
                    'missing' if selected else 'paused' if any(r['status']!='empty' for r in rows) else 'empty')
            return dict(status=status,active=selected and complete,done=done,total=doc['total'],
                        required=0 if complete else doc['total']-done+RESERVE,
                        rows=rows,version=version,manifest_sha256=pin,simulated=not real)
        before=inventory()
        if action=='status':
            return before
        if action in ('remove','cancel'):
            if action=='cancel' and before['status'] in ('verified','installed'):
                raise ValueError('완료된 버전은 제거를 선택하세요.')
            if active.exists() and active.stat().st_size==64 and active.read_text()==pin:
                active.unlink()
            for (directory,spec,item),row in zip(parts,before['rows']):
                owned=paths(directory,spec,filename(item))
                if row['status']=='damaged':
                    isolate(directory,owned)
                else:
                    for p in owned:
                        p.unlink(missing_ok=True)
            return inventory()
        if action=='resume' and before['status'] not in ('paused','missing','verified'):
            raise ValueError('재개 기록 없음')
        if before['status']=='damaged' and action!='retry':
            raise ValueError('손상된 조각 · 재시도 시 격리')
        if before['required']>shutil.disk_usage(folder).free:
            raise ValueError('저장 공간 부족')
        completed=before['done']
        for (directory,spec,item),row in zip(parts,before['rows']):
            if row['status']=='installed':
                continue
            if row['status']=='damaged':
                isolate(directory,paths(directory,spec,filename(item)))
            if request is None:
                raise ValueError('모의 전송기 필요')
            def notify(done,total):
                progress(completed+done-row['done'],doc['total'])
            receive(directory,spec,lambda offset:request(dict(item),offset),notify,name=filename(item))
            completed+=spec.size-row['done']
        final=inventory()
        if final['status'] not in ('verified','installed'):
            raise ValueError('전체 재검증 실패')
        _put(active,pin)
        return dict(final,status='installed',active=True)


def main():
    def emit(row):print(json.dumps(row,ensure_ascii=False),flush=True)
    command=None
    def control():
        nonlocal command
        if command is None and select.select([sys.stdin],[],[],.09)[0]:
            command='cancel' if sys.stdin.readline().strip()=='cancel' else 'pause'
        return command
    try:
        base,key,action=sys.argv[1:]
        try:
            result=manage(base,key,action,control=control,emit=emit)
        except InterruptedError:
            if not command:raise
            result=manage(base,key,'status')
        emit(result)
    except (ValueError,OSError,EOFError) as e:
        if isinstance(e,BlockingIOError):text='다른 창에서 전송하고 있습니다. 완료 후 새로 고치세요.'
        elif isinstance(e,OSError):text='저장 실패 · 쓰기 권한과 디스크 여유를 확인한 뒤 재시도하세요.'
        else:text=str(e)
        emit(dict(event='error',message=text))


if __name__=='__main__':main()
