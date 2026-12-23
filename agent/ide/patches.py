"""검사 대상 디렉터리에는 쓰지 않는다. 독립 복제본에서 표준 Git 패치를 검증한다."""
import codecs
import difflib
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import unicodedata

from agent.apply.controller import material
from agent.apply.files import digest
from agent.apply.transaction import require
from agent.repository.git import _read


def portable(path):
    for part in path.split('/'):
        require(not re.search(r'[<>:"\\|?*\x00-\x1f\u202a-\u202e\u2066-\u2069]',part)
                and not part.endswith((' ','.')) and not part.startswith('.')
                and not re.fullmatch(r'(?:CON|AUX|PRN|NUL|COM\d|LPT\d)(?:\..*)?',part,re.I),
                'Windows에서 모호한 경로')


def alias(path):
    return unicodedata.normalize('NFC',path).casefold()


def output(raw, body):
    result = (codecs.BOM_UTF8 if (raw or b'').startswith(codecs.BOM_UTF8) else b'') + body.encode()
    for b in (raw or b'',result):
        rest=b.replace(b'\r\n',b'')
        require(b'\r' not in rest and not (b'\r\n' in b and b'\n' in rest),'혼합 개행')
    if raw and b'\n' in raw and b'\n' in result:
        require((b'\r\n' in raw)==(b'\r\n' in result),'개행 변경')
    require(not body.startswith('\ufeff'),'예상하지 못한 BOM')
    return result


def unified(path,raw,data):
    def lines(b):
        parts=b.split(b'\n')
        return [s+b'\n' for s in parts[:-1]] + ([parts[-1]] if parts[-1] else [])
    a,b = ('a/'+path).encode(), ('b/'+path).encode()
    head = b'diff --git '+a+b' '+b+b'\n'
    if raw is None:
        head+=b'new file mode 100644\n'
    chunks=difflib.diff_bytes(difflib.unified_diff,lines(raw or b''),lines(data),
                             a+b'\t' if raw is not None else b'/dev/null',b+b'\t')
    return head+b''.join(line if line.endswith(b'\n') else line+b'\n\\ No newline at end of file\n' for line in chunks)


def check_patch(service,v):
    repo = service.repo
    repo.update(verify=True)
    material(service,v.id,v.number)
    require(not repo.scan.truncated,'불완전한 색인')
    paths=set(repo.tree())|set(v.files)
    require(len(set(map(alias,paths)))==len(paths),'경로 대소문자 또는 정규화 충돌')
    patch=b''
    expected={}
    with TemporaryDirectory(prefix='qa-check-') as name:
        root=Path(name)
        require(not root.is_relative_to(repo.root),'외부 임시 폴더 필요')
        for path,body in v.files.items():
            portable(path)
            current = repo.root
            for part in path.split('/'):
                if current.is_dir():
                    require(not any(alias(x)==alias(part) and x!=part for x in os.listdir(current)),'별칭 충돌')
                current=current/part
                require(not current.is_symlink(),'링크 경로')
            raw=_read(repo.root,path,repo.limits.max_bytes)
            require((digest(raw) if raw is not None else None)==v.plan.targets[path],'기준 파일 변경')
            file=root/path
            file.parent.mkdir(parents=True,exist_ok=True)
            if raw is not None:
                file.write_bytes(raw)
            expected[path]=output(raw,body)
            patch+=unified(path,raw,expected[path])
        require(len(patch)<8*1024*1024,'패치 한도 초과')
        env=dict(PATH='/usr/bin:/bin',HOME=name,GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL='/dev/null',
                 GIT_CEILING_DIRECTORIES=str(root.parent),GIT_ATTR_NOSYSTEM='1',GIT_ALLOW_PROTOCOL='')
        for options in (['--check'],[]):
            result=subprocess.run(['/usr/bin/git','apply','--no-index','--whitespace=nowarn',*options,'-'],
                input=patch,cwd=root,env=env,capture_output=True,timeout=10)
            require(result.returncode==0,'표준 Git 패치 검사 실패')
        require(all((root/p).read_bytes()==b for p,b in expected.items()),'패치 바이트 불일치')
    material(service,v.id,v.number)
    return dict(patch=patch.decode(),sha256=digest(patch),hashes={p:digest(b) for p,b in expected.items()},
                message='임시 사본에서 git apply --check 및 결과 바이트 대조 통과 · 원본 미변경')
