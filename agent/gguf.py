"""개인 일반 파일과 리비전·해시가 고정된 캐시만 허용한다."""
import hashlib
from pathlib import Path
import re
from agent.pinned import trusted_link


def parts(item):
    first=Path(item['path'])
    match=re.fullmatch(r'(.+)-(\d{5})-of-(\d{5})\.gguf',first.name,re.I)
    if match:
        total=int(match[3])
        if match[2]!='00001' or not 2<=total<=256:
            raise ValueError('분할 모델 첫 조각과 총 개수 확인')
        expected=[first.with_name(f'{match[1]}-{i:05d}-of-{total:05d}'+first.suffix) for i in range(1,total+1)]
    elif first.suffix.lower()=='.gguf' and not re.search(r'-\d+-of-',first.name,re.I):
        expected=[first]
    else:
        raise ValueError('GGUF 파일명 확인')
    rows=[item,*item.get('shards',[])]
    if [Path(r['path']) for r in rows]!=expected:
        raise ValueError('조각 누락, 중복 또는 모델 혼합')
    seen=set()
    for f,r in zip(expected,rows):
        if not f.is_absolute() or not f.is_file() or (f.resolve()!=f and not trusted_link(f,r.get("sha256"))) or f.stat().st_size<4:
            raise ValueError('조각 경로 또는 크기 오류')
        h=r.get('sha256','')
        identity=f.stat().st_dev,f.stat().st_ino
        if not re.fullmatch('[a-f0-9]{64}',h) or h in seen or identity in seen:
            raise ValueError('중복 조각 또는 SHA-256 오류')
        seen.update([h,identity])
    return rows


def verify(rows,check=lambda:None):
    for row in rows:
        with Path(row['path']).open('rb') as stream:
            if stream.read(4)!=b'GGUF':
                raise ValueError('GGUF 헤더 오류')
            stream.seek(0)
            digest=hashlib.sha256()
            while block:=stream.read(8*1024*1024):
                check()
                digest.update(block)
            if digest.hexdigest()!=row['sha256']:
                raise ValueError('조각 무결성 오류')
