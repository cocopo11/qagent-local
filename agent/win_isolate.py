"""Optional real Python check inside the existing Linux isolation worker, via WSL2."""
import json
import os
from pathlib import Path
import platform
import sys

if __name__=='__main__':
    if not (sys.flags.isolated and sys.flags.no_site and sys.dont_write_bytecode):
        raise SystemExit(2)
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from agent.verification.sandbox import LinuxPython
from agent.win_examples import cases, validate
from agent.win_project import MAX_PACKET, compare
from agent.why import require


def check(p):
    inputs=cases(p['cases'])
    runner=LinuxPython()
    require(runner.run({},[],'probe')['state']=='ready', '격리 환경을 확인하세요.')
    def trial(code):
        name=validate(code).name
        tests='import unittest\nimport subject\n\nclass Examples(unittest.TestCase):\n'
        for i,row in enumerate(inputs):
            tests+=f"""    def test_case_{i:02d}(self):
        actual = subject.{name}(*{row['args']!r})
        expected = {row['expected']!r}
        self.assertIs(type(actual), type(expected))
        self.assertEqual(actual, expected)
"""
        result=runner.run({'subject.py':code,'test_cases.py':tests},['test_cases.py'],'unittest')
        require(result['state']=='done' and result['total']==len(inputs) and not result.get('problems'),
                '격리 검사 중단 · 결과가 불완전합니다.')
        return [{'ok':r['status']=='pass'} for r in result['tests']]
    before,after=trial(p['original']),trial(p['candidate'])
    return dict(before=before,after=after,passed=all(r['ok'] for r in after))


if __name__=='__main__':
    try:
        require(sys.platform=='linux' and 'wsl2' in platform.release().lower() and
                os.getuid()!=0, '기본 WSL2 배포판과 일반 계정을 확인하세요.')
        raw=sys.stdin.buffer.read(MAX_PACKET+1)
        require(len(raw)<=MAX_PACKET,'입력 크기 초과')
        payload=json.loads(raw)
        if payload.get('kind')=='project':
            try:
                result=compare(payload,LinuxPython())
            except ValueError as exc:
                result={'error':str(exc)}
        else:
            require(len(raw)<=200000 and 'kind' not in payload,'예시 입력 오류')
            result=check(payload)
    except Exception:
        result={'error':'WSL2 격리 검사에 실패했습니다. 기본 배포판, 사용자 네임스페이스와 libseccomp를 확인하세요.'}
    print(json.dumps(result))
