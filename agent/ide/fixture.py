"""명시적으로 만든 예제 폴더에서만 사용하는 개발용 고정 응답."""
import json
import re
import time

from agent.execution import policy
from agent.repository.git import _read

MARKER=b'qagent-synthetic-v12\n'


class Fixture:
    def __init__(self,root):
        if _read(root,'.qagent-sample',128)!=MARKER:
            raise ValueError('고정 응답은 tools/sample12.py로 만든 합성 프로젝트에서만 사용합니다.')

    def profile(self):
        return dict(policy(),fixture=True,ready=True,engine='fixture',model='합성 예제 · 고정 응답',
                    runtime='Python · 추론 없음',adapter='미적용',length=32768,instance='fixture12')

    state=profile

    def switch(self,*args):
        raise ValueError('검증 모드에서 모델을 실행할 수 없습니다.')

    def generate(self,task,instance,prompt,limit,timeout=90,*,output_format=None):
        task.check()
        stats=dict(generated=0,input_tokens=0,seconds=0,stop='fixture')
        if output_format=='edits':
            edit=dict(op='replace',old='return x - 1',new='return x + 1',reason='공개 계약에 따라 증가량을 1로 수정')
            if '새 파일 create' in prompt:
                edit.update(op='create',old='',reason='공개 증가 계약 확인',
                    new='import unittest\nfrom service import inc\n\nclass Example(unittest.TestCase):\n    def test_positive(self):\n        self.assertEqual(inc(4), 5)\n')
            elif '실패 예제' in prompt and 'return x + 2' not in prompt:
                edit.update(new='return x + 2',reason='자동 수정 실습을 위한 실패 예제')
            return json.dumps(dict(edits=[edit])),stats
        if output_format=='review':
            row=dict(severity='Major',file='service.py',code='    return x - 1',summary='증가 함수가 값을 줄입니다.',
                     condition='정수 4가 입력될 때',expected='5',actual='3',impact='카운터가 반대로 이동합니다.',
                     fix='1을 더한 값을 반환합니다.',test='inc(4)의 결과가 5인지 확인합니다.',confidence='공개 계약과 비교')
            return json.dumps(dict(status='issues',issues=[row])),stats
        if output_format:
            return json.dumps(dict(tool='done',arg='')),stats
        text=('**inc** 함수는 정수에 1을 더하도록 정의됐지만 지금은 1을 빼고 있습니다.\n\n'
              '```python\ninc(4)  # 현재 결과는 3\n```\n\n'
              '함수의 반환식과 호출부를 확인하고, 기존 테스트로 수정 전후의 결과를 비교하세요.')
        if '긴 응답' in prompt:
            text+='\n\n프로젝트의 관련 함수와 공개 호출 규약을 확인합니다. '*24
        for chunk in re.findall(r'[\s\S]{1,5}',text):
            task.check()
            task.send('delta',text=chunk)
            time.sleep(.018)
        return text,stats
