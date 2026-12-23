"""Only this reviewed distribution can reach the network."""
from pathlib import Path
import http.client
import re
from urllib.parse import urlsplit
from agent.execution import require_execution
from agent.model_catalog import validate

REPO = 'unsloth/Qwen4-35B-A3B-GGUF'
REV = '3260a77d6f04ad2a5b227b1915b6a1d148140fad'
MODEL = 'Qwen4-35B-A3B-UD-Q4_K_XL'
ID = MODEL.lower()
FILES = [
    dict(name=f'{ID}-{i:05}-of-00002.gguf', size=n, sha256=h)
    for i,(n,h) in enumerate((
        (24719106144,'df7f699db92f4950ec820c89925eb40d912ea6a4c3f0388610b37ffe8a9421e6'),
        (11520258240,'419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4')),1)
]
MODEL_DOC = dict(schema=1,kind='model',id=ID,profile='high',version='1.0.0',revision=REV,
                 license='Apache-2.0',backends={'llama.cpp':'b13435'},format='GGUF',
                 total=sum(f['size'] for f in FILES),files=FILES)
PIN = validate(MODEL_DOC)


def remote(item):
    if item not in FILES:
        raise ValueError('고정된 카탈로그 조각만 지원합니다.')
    return 'UD-Q4_K_XL/'+MODEL+item['name'][len(ID):]


def hub():
    return Path.home()/'.cache/huggingface/hub'


def snapshot(item):
    return hub()/('models--'+REPO.replace('/','--'))/'snapshots'/REV/remote(item)


def trusted_link(path,digest):
    # The HF snapshot and content store can each have one link. No arbitrary
    # symlinks, even in the same directory. The content is still hashed at load.
    for item in FILES:
        snap=snapshot(item)
        if digest!=item['sha256'] or path!=snap or path.parent.resolve()!=path.parent:
            continue
        blob=snap.parents[3]/'blobs'/digest
        if not snap.is_symlink() or snap.readlink()!=Path('../../../blobs')/digest:
            return False
        actual=snap.resolve(strict=True)
        if actual==blob:
            return True
        return (blob.parent.resolve()==blob.parent and blob.is_symlink()
                and bool(re.fullmatch('[0-9a-f]{64}',actual.name))
                and actual==hub()/'blobs'/actual.name[:2]/actual.name
                and blob.readlink()==Path('../../blobs')/actual.name[:2]/actual.name)
    return False


def describe(files,owner):
    rows=[dict(path=str(p),sha256=f['sha256']) for p,f in zip(files,FILES,strict=True)]
    return dict(rows[0],shards=rows[1:],source=REPO,version=REV,bytes=MODEL_DOC['total'],owner=owner)


def cached():
    paths=[snapshot(f) for f in FILES]
    if all(p.is_file() and p.stat().st_size==f['size'] and
           (p.resolve()==p or trusted_link(p,f['sha256'])) for p,f in zip(paths,FILES)):
        return describe(paths,'사용자 HF 캐시')


def check_range(response,offset,item):
    size=item['size']
    if (response.status!=206 or response.getheader('Content-Range')!=f'bytes {offset}-{size-1}/{size}'
            or response.getheader('Content-Length')!=str(size-offset)
            or response.getheader('Content-Encoding','identity')!='identity'):
        raise ValueError('서버 범위 응답이 일치하지 않습니다. 중간본을 유지합니다.')


def download(item,offset):
    require_execution()
    url='https://huggingface.co/'+REPO+'/resolve/'+REV+'/'+remote(item)
    if not 0<=offset<item['size']:
        raise ValueError('전송 위치 오류')
    def blocks():
        target=url
        for step in range(4):
            u=urlsplit(target)
            if (u.scheme!='https' or u.port or u.username is not None or
                    not re.fullmatch(r'(?:huggingface\.co|[a-z0-9.-]+\.(?:hf\.co|huggingface\.co))',u.netloc)):
                raise ValueError('승인되지 않은 전송 대상')
            conn=http.client.HTTPSConnection(u.hostname,timeout=30)
            try:
                conn.request('GET',u.path+('?'+u.query if u.query else ''),
                             headers={'Range':f'bytes={offset}-','Accept-Encoding':'identity'})
                r=conn.getresponse()
                if not step and (r.getheader('X-Repo-Commit')!=REV or
                        r.getheader('X-Linked-Etag','').strip('"')!=item['sha256'] or
                        r.getheader('X-Linked-Size')!=str(item['size'])):
                    raise ValueError('원격 리비전·크기·SHA-256 불일치')
                if r.status in (301,302,303,307,308):
                    target=r.getheader('Location','')
                    continue
                check_range(r,offset,item)
                while chunk:=r.read(4*1024*1024):
                    yield chunk
                return
            except (OSError,http.client.HTTPException):
                raise ValueError('HTTPS 전송 실패 · 네트워크를 확인하고 재개하세요.') from None
            finally:
                conn.close()
        raise ValueError('전송 경로 변경 한도 초과')
    return REV,offset,item['size'],blocks()


def transfer_progress(task, label):
    import time
    first = start = None
    def report(done, total):
        nonlocal first, start
        task.check()
        now=time.monotonic()
        if first is None:
            first,start=done,now
        rate=(done-first)/(now-start) if now>start and done>first else None
        task.send('installProgress',label=label,done=done,total=total,rate=rate,
                  eta=(total-done)/rate if rate else None)
        task.progress(f'{label} · {100*done/total:.1f}%'+(' · SHA-256 확인 중' if done==total else ''))
    return report


def manage(base,action,task):
    from agent.model_store import bundle
    import shutil
    require_execution()
    folder=Path(base)/'.qagent-models'/('set-'+ID)/MODEL_DOC['version']
    cache=cached()
    if action not in ('status','install','resume','retry','cancel','remove'):
        raise ValueError('지원하지 않는 설치 작업')
    if cache and action in ('install','resume','retry'):
        raise ValueError('이미 보유한 HF 캐시가 있습니다. 검사 후 프로필로 연결하세요.')
    progress=transfer_progress(task,'GGUF')
    task.progress('관리 모델과 중간본 SHA-256 확인 중')
    result=bundle(base,MODEL_DOC,action,download,progress)
    return dict(result,free=shutil.disk_usage(base).free,cache=cache,revision=REV,repo=REPO,
                license=MODEL_DOC['license'],files=FILES,model=MODEL,
                urls=['https://huggingface.co/'+REPO+'/resolve/'+REV+'/'+remote(f) for f in FILES],
                installed=describe([folder/f['name'] for f in FILES],'QAgent 관리') if result['active'] else None)
