"""구조화된 주장, 인용, 실행 결과를 분리한다. 모델의 판정은 증거로 쓰지 않는다."""
import json

from agent.edit_contract import parse
from agent.local.formats import FIELDS
from agent.terminal.tools import compact


def decode(raw, book, *, allow_fence=False):
    from agent.terminal.loop import issues
    obj = parse(raw, fence=allow_fence)
    if (not isinstance(obj,dict) or set(obj) != {'status','issues'} or
        obj['status'] not in ('issues','clean','unknown') or type(obj['issues']) is not list
        or len(obj['issues'])>6 or bool(obj['issues']) != (obj['status']=='issues')):
        raise ValueError('리뷰 구조')
    strict = True
    for item in obj['issues']:
        if type(item) is not dict or set(item) != set(FIELDS):
            raise ValueError('리뷰 필드')
        for k,v in item.items():
            if type(v) is not str:
                if k not in ('condition','actual','expected','confidence'):
                    raise ValueError('리뷰 필드 형식')
                strict = False
                item[k] = compact(v)
            if not item[k].strip():
                raise ValueError('빈 설명')
    rows = issues(compact(obj),book)
    for item in rows:
        item['verification'] = '원문 위치 일치 · 의미 미검증' if item['proof']['location'] else '원문 위치 미확인'
    return obj['status'], rows, strict


def literals(item):
    """JSON 리터럴만 받는다. 자유 서술과 코드 표현식은 자동 실행하지 않는다."""
    values = []
    for name in ('condition','actual','expected'):
        text=item[name]
        if len(text)>1000:
            return
        try:
            val=parse(text)
            json.dumps(val, allow_nan=False)
        except (ValueError, RecursionError, TypeError):
            return
        values.append(val)
    args,actual,expected=values
    if type(args) is list and len(args)<=8 and compact(actual)!=compact(expected):
        return args,actual,expected


def witness(files, function, args, output):
    """격리기에 독립 스냅샷을 전달한다. 신뢰한 호출 이름과 JSON 값을 분리한다."""
    from agent.corpus.check import trial
    if not function.isidentifier() or function.startswith('_'):
        return None
    payload=json.dumps([args,output],ensure_ascii=True,allow_nan=False)
    if len(payload)>12000:
        return None
    check = ('import unittest, service, json\nclass Claim(unittest.TestCase):\n'
             '    def test_case(self):\n'
             f'        args, expected = json.loads({payload!r})\n'
             f'        actual = service.{function}(*args)\n'
             '        self.assertEqual(json.dumps(actual,sort_keys=True),json.dumps(expected,sort_keys=True))\n')
    res=trial(files,check)
    if res['state']!='done':
        return None
    match=next((t for t in res['tests'] if t['name']=='test_external.Claim.test_case'),None)
    if not match or match['status']=='error':
        return None
    return match['status']=='pass'
