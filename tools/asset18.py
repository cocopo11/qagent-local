"""오프라인 배포 준비용 범위 수신기. 전송기와 모델 실행기는 포함하지 않는다."""
from dataclasses import dataclass, asdict
from hashlib import sha256
from pathlib import Path
import fcntl
import json
import os
import re
import tempfile

PROFILES = {'high': 'local-candidate', 'low': 'deferred'}


@dataclass(frozen=True)
class Asset:
    profile: str
    revision: str
    size: int
    digest: str

    def __post_init__(self):
        if PROFILES.get(self.profile) != 'local-candidate':
            raise ValueError('비활성 배포 프로필')
        if not re.fullmatch('[A-Za-z0-9_-]{1,96}', self.revision):
            raise ValueError('리비전')
        if type(self.size) is not int or self.size <= 0 or not re.fullmatch('[0-9a-f]{64}', self.digest):
            raise ValueError('파일 명세')


def prefix(path, length):
    state = sha256()
    with path.open('rb') as f:
        while length:
            block = f.read(min(1048576, length))
            if not block:
                raise ValueError('중간 파일 잘림')
            state.update(block)
            length -= len(block)
    return state


def _checkpoint(meta, spec, offset, state):
    """완료 위치는 해당 데이터의 flush와 fsync가 끝난 뒤에만 게시한다."""
    with tempfile.TemporaryDirectory(dir=meta.parent) as tmp:
        stage = Path(tmp) / 'offset'
        with stage.open('w') as fd:
            json.dump(dict(asset=asdict(spec), offset=offset, prefix=state.hexdigest()), fd)
            fd.flush()
            os.fsync(fd.fileno())
        stage.replace(meta)


def _quarantine(part, meta):
    """최종 검증에 실패한 조각과 기록을 잠금 안에서 별도 보존한다."""
    rejected = Path(tempfile.mkdtemp(prefix='.rejected-', dir=part.parent))
    saved = rejected / meta.name
    meta.rename(saved)
    try:
        part.rename(rejected / part.name)
    except OSError:
        saved.rename(meta)
        raise
    return rejected


def destination(folder, spec, name=None):
    if name is not None and not re.fullmatch(r'[a-z0-9_-]+[.]gguf', name):
        raise ValueError('관리 파일 이름 오류')
    return folder / (name or spec.profile + '-' + spec.digest)


def receive(folder, spec, request, progress=lambda done,total: None, *, name=None):
    """request(offset) -> (revision, start, total, bytes iterable). 수신 완료 후에만 게시."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = destination(folder,spec,name)
    part = target.with_suffix('.part')
    meta = target.with_suffix('.json')
    lock = target.with_suffix('.lock')
    with lock.open('a') as owner:
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if any(p.is_symlink() or (p.exists() and not p.is_file()) for p in (part,meta,target)):
            raise ValueError('일반 파일만 허용')
        if target.exists():
            if target.stat().st_size != spec.size or prefix(target,spec.size).hexdigest() != spec.digest:
                raise ValueError('기존 파일 손상')
            return target
        offset = 0
        if meta.exists():
            record = json.loads(meta.read_bytes())
            if not isinstance(record, dict) or not {'offset', 'asset', 'prefix'} <= record.keys():
                raise ValueError('잘못된 중간 파일 기록')
            offset = record['offset']
            if record['asset'] != asdict(spec) or type(offset) is not int or not 0 <= offset <= spec.size:
                raise ValueError('다른 파일의 재개 기록')
            state = prefix(part,offset)
            if state.hexdigest() != record['prefix']:
                raise ValueError('중간 파일 해시 오류')
        else:
            state = sha256()
            if part.exists() and part.stat().st_size:
                raise ValueError('기록 없는 중간 파일 보존')
        if offset < spec.size:
            revision, start, size, blocks = request(offset)
            if (revision,start,size) != (spec.revision,offset,spec.size):
                raise ValueError('범위 또는 리비전 불일치')
            with part.open('r+b' if part.exists() else 'xb') as stream:
                stream.truncate(offset)  # 완료 기록을 쓰기 전에 중단된 꼬리만 제외
                stream.seek(offset)
                if not meta.exists():
                    # 첫 조각 저장 뒤 진행 기록을 교체하기 전에 종료돼도 0부터 재개한다.
                    stream.flush()
                    os.fsync(stream.fileno())
                    _checkpoint(meta, spec, 0, state)
                for block in blocks:
                    if not isinstance(block,bytes) or not block or offset+len(block)>size:
                        raise ValueError('범위를 벗어난 조각')
                    stream.write(block)
                    stream.flush()
                    os.fsync(stream.fileno())
                    state.update(block)
                    offset += len(block)
                    _checkpoint(meta, spec, offset, state)
                    progress(offset,size)
        if offset != spec.size:
            raise EOFError('미완료. 같은 명세로 재개 가능')
        if part.stat().st_size != spec.size or prefix(part,offset).hexdigest() != spec.digest:
            rejected = _quarantine(part, meta)
            raise ValueError(f'최종 크기 또는 SHA-256 불일치. {rejected.name}에 보관했습니다.')
        os.link(part,target)  # 이미 존재하는 파일을 덮어쓰지 않는다.
        part.unlink()
        meta.unlink()
        return target
