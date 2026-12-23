"""파일 변경 없이 편집기에서 확인할 본문을 준비한다."""
import ast
import codecs
import os
import re
import stat
from urllib.parse import unquote, urlsplit

from agent.apply.files import digest, filesystem, walk
from agent.apply.transaction import require
from agent.repository.git import _read
from agent.terminal.tools import guard
from .patches import check_patch, output

V9FS = 0x01021997


def windows_drive(root):
    with walk(root) as fd:
        return filesystem(fd) == V9FS and bool(re.match(r'^/mnt/[a-z]/', str(root)))


def identity(root, path, doc):
    require(type(doc) is dict and set(doc) == {'uri','version','body','eol','instance'},
            '편집기 스냅샷 누락')
    uri = urlsplit(doc['uri'])
    require(uri.scheme == 'file' and not (uri.netloc or uri.query or uri.fragment)
            and unquote(uri.path, errors='strict') == str(root / path)
            and type(doc['version']) is int and doc['version'] >= 1
            and re.fullmatch('[a-f0-9]{32}',doc['instance']), '문서 식별자 또는 버전 불일치')


def snapshot(service, v, doc):
    require(windows_drive(service.root), '버퍼 적용은 WSL의 Windows 드라이브 전용입니다.')
    require(len(v.files)==1, '여러 파일은 전체 패치를 사용하세요.')
    path, = v.files
    require(path.endswith('.py') and v.plan.targets[path] is not None, '저장된 기존 Python 파일만 지원합니다.')
    identity(service.root, path, doc)
    checked = check_patch(service, v)
    target = service.root / path
    st = target.lstat()
    require(target.resolve(strict=True)==target and stat.S_ISREG(st.st_mode) and st.st_nlink==1
            and st.st_mode & 0o222 and os.access(target, os.W_OK), '읽기 전용, 별칭 또는 링크 파일')
    raw = _read(service.root,path,service.repo.limits.max_bytes)
    require(raw is not None and digest(raw)==v.plan.targets[path], '디스크 원문 변경')
    before = raw.decode('utf-8-sig')
    after = v.files[path]
    data = output(raw,after)
    require(before==v.original[path] and doc['body']==digest(before.encode()) and before!=after
            and digest(data)==checked['hashes'][path], '문서 또는 변경 내용 불일치')
    require(doc['eol'] in ('LF','CRLF') and before.endswith('\n')==after.endswith('\n')
            and all('\n' not in text or ('CRLF' if '\r\n' in text else 'LF')==doc['eol']
                    for text in (before,after)), '개행 형식 변경 · 패치를 사용하세요.')
    return dict(path=path, before=digest(raw), after=digest(data), text=after,
                bom=raw.startswith(codecs.BOM_UTF8), patch=checked['patch'],
                fingerprint=service.proposals.seals[v.label], doc=doc)


def buffer(service, v, doc, task):
    task.progress('문서 버전과 원본 바이트 검사 중')
    checked=snapshot(service,v,doc)
    job=dict(kind='buffer', id='B'+task.ids['request'][:12], proposal=v.label,
             fingerprint=checked['fingerprint'], document=doc,
             files=[dict(path=checked['path'], before=dict(hash=checked['before']),
                         after=dict(hash=checked['after']))])
    task.approve(job,checked['patch'],None)
    task.check()
    require(snapshot(service,v,doc)==checked,'승인 후 원본 또는 제안 변경')
    task.check()
    return {k:v for k,v in checked.items() if k!='patch'}


def memory(service, p):
    """한 문서의 메모리 전용 구문 검사. 디스크 색인·모델·대화 문맥과 합치지 않는다."""
    files,_=service.targets({'files':p['files']})
    require(len(files)==1 and files[0].endswith('.py'), '현재 Python 문서 하나만 분석할 수 있습니다.')
    path=files[0]
    doc=p['doc']
    identity(service.root,path,doc)
    text=p['body']
    require(isinstance(text,str) and len(text.encode()) <= 32768 and digest(text.encode())==doc['body'],
            '메모리 분석은 동일한 32 KiB 이하 본문만 지원합니다.')
    guard(text)
    lo,hi=p.get('range') or (1,max(1,len(text.splitlines())))
    require(type(lo)==type(hi)==int and 1<=lo<=hi<=max(1,len(text.splitlines())),'문서 선택 범위 오류')
    rows=[]
    intro=f'미저장 버퍼 · {path} v{doc["version"]} · 정적 분석만 수행'
    try:
        tree=ast.parse(text)
    except (ValueError, SyntaxError, RecursionError) as e:
        return dict(text=intro+f'\n구문 확인 필요 · {getattr(e,"lineno",None) or "?"}행', symbols=[], complete=False)
    for n in ast.walk(tree):
        if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)) and n.lineno<=hi and n.end_lineno>=lo:
            calls=sorted({c.func.id for c in ast.walk(n) if isinstance(c,ast.Call) and isinstance(c.func,ast.Name)})
            rows.append(dict(qualified=n.name,kind='class' if isinstance(n,ast.ClassDef) else 'function',
                             start=n.lineno,end=n.end_lineno,calls=calls[:10]))
    overview=[f"{r['qualified']} · {r['start']}–{r['end']}행" +
              (' · 호출 '+', '.join(r['calls']) if r['calls'] else '') for r in rows[:40]]
    return dict(text='\n'.join([intro, '구문 분석 성공 · 의미 검토 및 테스트 미실행',*overview]),
                symbols=rows[:100],complete=False)
