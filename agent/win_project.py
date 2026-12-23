"""A Windows proposal checked against the same indexed Python tests in two WSL2 sandboxes."""
import json
from pathlib import PurePosixPath
import unicodedata

from agent.repository.explorer import safe_relative, path_policy, text_reason
from agent.why import require, digest

MAX_PACKET = 4 * 1024**2
MAX_SOURCE = 2 * 1024**2


def test_name(path):
    # Same discovery rule as verification.project, without importing the Linux worktree controller.
    name = PurePosixPath(path).name
    return name.startswith('test_') or name.endswith('_test.py') or name in ('test.py','tests.py')


def protected(path):
    path = path.casefold()
    return (test_name(path) or PurePosixPath(path).name == 'conftest.py' or
            bool(set(PurePosixPath(path).parts[:-1]) & {'test','tests','__tests__','fixtures','answers','solutions','hidden_tests'}))


def discover(files, target):
    require(isinstance(files,dict) and 1 <= len(files) <= 512 and target in files and not protected(target),
            '프로젝트 검사에는 일반 Python 원본과 최대 512개 파일이 필요합니다.')
    aliases = set()
    size = 0
    for path, body in files.items():
        safe_relative(path)
        parts = path.split('/')
        key = unicodedata.normalize('NFC',path).casefold()
        require(path.endswith('.py') and not path.startswith('-') and key not in aliases
                and not any(':' in k or k.endswith((' ','.')) for k in parts)
                and not path_policy(path) and isinstance(body,str), '검사할 파일 경로와 이름을 확인하세요.')
        aliases.add(key)
        raw = body.encode()
        size += len(raw)
        require(len(raw) <= 250000 and size <= MAX_SOURCE and text_reason(raw)[0] == body,
                '격리할 Python 소스는 합계 2 MiB 이내이며 민감한 내용이 없어야 합니다.')
    tests = sorted(k for k in files if test_name(k))
    require(tests, '색인에 test_*.py, *_test.py, test.py 또는 tests.py가 없습니다.')
    return tests


def snapshot(files, target, stamp, excluded):
    require(not excluded, '읽지 못한 Python 파일이 있습니다. 제외 규칙과 파일 상태를 확인하세요.')
    tests = discover(files,target)
    return dict(files=files,tests=tests,target=target,stamp=stamp,
                size=sum(len(text.encode()) for text in files.values()))


def compare(payload, runner):
    require(set(payload)=={'kind','files','target','tests','after','runner'} and payload['kind']=='project'
            and payload['runner'] in ('unittest','pytest'), '프로젝트 검사 요청 오류')
    files, target, after = payload['files'], payload['target'], payload['after']
    tests = discover(files,target)
    changed = dict(files)
    changed[target] = after
    require(files[target]!=after and tests==payload['tests']==discover(changed,target),
            '프로젝트 원문 또는 검사 목록이 바뀌었습니다.')
    require(runner.run({},[],'probe')['state']=='ready', 'WSL2 격리 기능을 확인하세요.')

    def trial(sources):
        result = runner.run(sources,tests,payload['runner'])
        require(result['state']=='done' and not result.get('problems') and 0<result['total']==len(result['tests']),
                '검사 수집 실패 또는 실행 중단 · 테스트, 의존성과 격리 환경을 확인하세요.')
        rows = {row['name']:row['status'] for row in result['tests']}
        require(len(rows)==result['total'] and all(v in ('pass','fail','skip','error') for v in rows.values()),
                '검사 식별자나 상태가 올바르지 않습니다.')
        return rows

    before, final = trial(files), trial(changed)
    require(before.keys()==final.keys(), '변경 전후 수집된 테스트가 다릅니다.')
    def counts(rows):
        return {k:sum(status==k for status in rows.values()) for k in ('pass','fail','skip','error')}
    return dict(total=len(final),before=counts(before),after=counts(final),
                passed=all(x=='pass' for x in final.values()),
                testDigest=digest(json.dumps(sorted(final),ensure_ascii=True)),
                failed=[k for k in sorted(final) if final[k]!='pass'][:8])
