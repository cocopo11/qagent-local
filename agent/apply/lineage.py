"""인증된 완료 일지로 경로별 마지막 유효 적용과 현재 객체를 복원한다."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Head:
    owner: str
    event: str
    chain: list
    result: dict

    def matches(self, row):
        return self.chain == row['chain'] and self.result == row['before']


def payload(meta):
    return tuple(meta.get(k) for k in ('hash', 'mode', 'gid'))


def replay(log):
    heads = {}
    origins = {}
    for key in log.ids():
        job = log.load(key)
        if job['state']=='복구 완료':
            continue
        for row in job['files']:
            path = row['path']
            last = heads.pop(path, None)
            if job['state'] != '완료' or job.get('schema') != 2:
                # 구형 기록에는 파일 생성 시각과 선행 작업 증명이 없다.
                continue
            if job['kind'] == 'apply':
                owner = key
                prior = last.owner if last and last.matches(row) and row['previous'] == last.event else ''
                origins[key,path] = prior, row['before']
            else:
                source = job['source']
                if not (last and last.owner == source and last.matches(row)
                        and row['previous'] == last.event and (source,path) in origins):
                    continue
                owner, original = origins[source,path]
                if payload(original) != payload(row['after']):
                    raise ValueError('복원 결과와 적용 원본 불일치 · '+path)
            if owner:
                heads[path] = Head(owner, key, row['chain'], row['after'])
    return heads


def connect(log, job, rows):
    heads = replay(log)
    for row in rows:
        path = row['path']
        last = heads.get(path)
        linked = last and last.matches(row)
        row['previous'] = last.event if linked else ''
        if job['kind'] == 'undo':
            if not linked:
                raise ValueError('되돌리기 충돌 · 외부 편집, 파일 교체 또는 작업 관계 미확인 · '+path)
            if last.owner != job['source']:
                raise ValueError(f"되돌리기 순서 충돌 · {path}의 {last.owner} 작업을 먼저 확인하세요.")
