"""Versioned local inventory. No URL, file opening or executable paths from metadata."""
from hashlib import sha256
import json
import re


# Shared by the Linux installer, Windows store and Windows CUDA verifier.
QWEN4_PARTS = (
    (24719106144,'df7f699db92f4950ec820c89925eb40d912ea6a4c3f0388610b37ffe8a9421e6'),
    (11520258240,'419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4')
)


def fingerprint(record):
    data=json.dumps(record,sort_keys=True,separators=(',',':'),ensure_ascii=True)
    return sha256(data.encode()).hexdigest()


def validate(doc):
    """Check the logical GGUF names, not paths to user-owned model files."""
    fields={'schema','id','version','revision','profile','format','license','backends','total','files','kind'}
    if (type(doc) is not dict or set(doc)!=fields or type(doc['schema']) is not int or doc['schema']!=1
            or doc['format']!='GGUF' or doc['profile'] not in ('high','low') or doc['kind'] not in ('synthetic','model')):
        raise ValueError('지원하지 않는 manifest')
    def matches(value,pattern):
        return type(value) is str and re.fullmatch(pattern,value)
    if (not matches(doc['id'],r'[a-z][a-z0-9_-]{0,62}')
            or not matches(doc['version'],r'[0-9]{1,8}(?:\.[0-9]{1,8}){2}')
            or not matches(doc['revision'],r'[A-Za-z0-9_-]{1,96}')
            or not matches(doc['license'],r'[A-Za-z0-9][A-Za-z0-9+.-]{0,95}')):
        raise ValueError('모델 ID, 버전, 리비전 또는 라이선스')
    backends=doc['backends']
    if not isinstance(backends,dict) or not backends or any(
            not matches(k,r'[a-z][a-z0-9_.-]{0,47}') or not matches(v,r'[A-Za-z0-9][A-Za-z0-9_.-]{0,95}')
            for k,v in backends.items()):
        raise ValueError('호환 백엔드와 빌드 식별자 필요')
    files=doc['files']
    if not isinstance(files,list) or not 1<=len(files)<=1024:
        raise ValueError('파일 개수')
    total=0
    for i,item in enumerate(files,1):
        suffix='' if len(files)==1 else f'-{i:05}-of-{len(files):05}'
        if (type(item) is not dict or set(item)!={'name','size','sha256'}
                or item['name']!=doc['id']+suffix+'.gguf' or type(item['size']) is not int
                or not 0<item['size']<2**63 or not matches(item['sha256'],'[a-f0-9]{64}')):
            raise ValueError('조각 이름, 순서, 크기 또는 SHA-256')
        total+=item['size']
    if type(doc['total']) is not int or total!=doc['total'] or total>=2**63:
        raise ValueError('전체 용량 불일치')
    return fingerprint(doc)


def catalog(*fixtures):
    """Only test manifests are accepted. Release inventory is intentionally empty."""
    models={}
    for doc in fixtures:
        digest=validate(doc)
        if doc['kind']!='synthetic' or doc['profile']!='high':
            raise ValueError('배포 미승인 또는 비활성 프로필')
        versions=models.setdefault(doc['id'],{})
        if doc['version'] in versions:
            raise ValueError('중복 버전')
        versions[doc['version']]=dict(manifest_sha256=digest,revision=doc['revision'],total=doc['total'])
    return dict(schema=1,profiles={'high':'simulation-only','low':'disabled'},published=[],fixtures=models)
