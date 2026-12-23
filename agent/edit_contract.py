"""편집 응답의 구문과 연산 진단. 원문을 추정하거나 권한 판정을 대신하지 않는다."""
import ast
import json
import math
import re

FENCE = re.compile(r'\x60{3}json[ \t]*\r?\n(.*?)\r?\n\x60{3}', re.S)
FIELDS = {'op', 'old', 'new', 'reason'}


class Invalid(ValueError):
    def __init__(self, code, **info):
        self.code = code
        self.info = info
        super().__init__(code)


def unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise Invalid('duplicate_key')
    return obj


def reject(_):
    raise Invalid('invalid_number')


def finite(s):
    n=float(s)
    return n if math.isfinite(n) else reject(s)


def parse(raw, *, fence=False):
    s = raw.strip()
    match = FENCE.fullmatch(s) if fence else None
    try:
        return json.loads(match[1] if match else s, object_pairs_hook=unique, parse_constant=reject,parse_float=finite)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise Invalid('json') from exc


def schema(obj):
    return (type(obj) is dict and set(obj) == {'edits'} and type(obj['edits']) is list
            and 1 <= len(obj['edits']) <= 8 and all(type(e) is dict and set(e) == FIELDS
            and all(type(x) is str for x in e.values()) for e in obj['edits']))


def inspect_response(raw, truncated=False):
    """태그는 중복 가능하다. 배열 안 객체와 부가 설명은 자동 복원하지 않는다."""
    s = raw.strip()
    flags = []
    if '\x60\x60\x60' in s:
        flags.append('markdown')
    if re.search(r'<(?:/?think|/?reasoning)>', s, re.I):
        flags.append('thinking')
    if truncated:
        flags.append('truncated')
    obj = None
    valid = False
    try:
        obj = parse(s, fence=True)
        valid = True
    except Invalid:
        # 주변 문장이 있는 경우도 별도 진단한다. 중첩 또는 미완성 외피에서 내부 객체를 꺼내지 않는다.
        block = FENCE.search(s)
        if block and (block.start() or block.end() < len(s)):
            flags.append('mixed')
        left = s.find('{')
        if left >= 0 and not re.search(r'[\[\]{}]', s[:left]):
            try:
                value, end = json.JSONDecoder(object_pairs_hook=unique, parse_constant=reject,parse_float=finite).raw_decode(s, left)
                if not re.search(r'[{}]', s[end:]) and not re.search(r'\x60{3}(?:json|python)', s[end:]):
                    if 'mixed' not in flags:
                        flags.append('mixed')
                    if schema(value):
                        flags.append('mixed_unique_object')
            except (ValueError, RecursionError):
                pass
        if re.search(r'(?m)^(?:\x60{3}(?:py|python)\s*$|(?:async )?def |class |from \w+ import |import \w+)', s):
            flags.append('code_only')
        if not truncated and not set(flags).intersection(('mixed','code_only','thinking')):
            flags.append('other_format')
    if valid and not schema(obj):
        flags.append('schema_mismatch')
    if type(obj) is list:
        flags.append('array_root')
    if type(obj) is dict and any(k in obj for k in ('path','file','symbol')):
        flags.append('target_field')
    return dict(flags=flags, unique_object=type(obj) is dict and not truncated,
                schema=schema(obj) and not truncated, strict=schema(obj) and not flags)


def operation(op, old, new, source, exists, count):
    if op not in ('create','insert','replace','delete_range') or (op == 'create') == exists:
        raise Invalid('operation')
    if op == 'create' and (old or count != 1) or op == 'delete_range' and new:
        raise Invalid('operation')
    if not old.strip() and op in ('replace','delete_range'):
        raise Invalid('old_mismatch', matches=0)
    a = source.find(old) if old else len(source)
    if a < 0:
        raise Invalid('old_mismatch', matches=0)
    if old and source.find(old, a+1) >= 0:
        raise Invalid('duplicate_location', matches='2+')
    if op != 'delete_range' and not new.strip():
        raise Invalid('empty_result', operation=op, matches=1 if old else 0)
    b = a + len(old)
    if op == 'insert':
        a = b
    if source[a:b] == new:
        raise Invalid('no_change')
    return a, b


def apply(source, obj, exists=True):
    if not schema(obj):
        raise Invalid('fields')
    edits = []
    for e in obj['edits']:
        if not e['reason'].strip():
            raise Invalid('fields')
        old, new = e['old'], e['new']
        a, b = operation(e['op'], old, new, source, exists, len(obj['edits']))
        if any(a == x or a < y and b > x for x, y, _ in edits):
            raise Invalid('overlap')
        edits.append((a,b,new))
    body = source
    for a,b,new in sorted(edits, reverse=True):
        body = body[:a] + new + body[b:]
    if body == source:
        raise Invalid('no_change')
    if not body.strip():
        raise Invalid('empty_result')
    try:
        ast.parse(body)
    except (ValueError, SyntaxError, RecursionError) as exc:
        raise Invalid('indentation' if isinstance(exc, IndentationError) else 'ast',
                      line=getattr(exc, 'lineno', None)) from exc
    return body


def hint(code):
    return {
        'json':'코드 블록이나 설명 없이 닫힌 JSON 한 개만 출력하세요.',
        'truncated':'출력이 잘렸습니다. 중복 설명과 긴 예시를 빼고 최소 편집만 보내세요.',
        'old_mismatch':'old를 원본에서 들여쓰기와 줄바꿈까지 그대로 복사하세요.',
        'duplicate_location':'원문 위치가 여러 곳입니다. 앞뒤 행을 포함해 한 곳만 지정하세요.',
        'empty_result':'replace에는 대체 코드가 필요합니다. 삭제 권한이 있을 때만 delete_range를 사용하세요.',
        'operation':'기존 파일은 replace 또는 insert, 새 파일은 create 한 건만 사용하세요.',
        'overlap':'같은 원문 범위를 한 번만 편집하세요.',
        'indentation':'원본 블록 깊이에 맞게 공백과 줄바꿈을 복원하세요.',
        'ast':'새 코드의 괄호와 Python 구문을 확인하세요.',
        'fields':'edits 안에 op, old, new, reason 문자열을 모두 채우세요.',
    }.get(code, '원래 권한과 출력 형식을 지키고 최소 변경을 다시 제시하세요.')


def structured(raw,kind,*,small=False):
    """중복 키와 비유한 수를 복원 전에 거부한다. 원본 객체로 검증한다."""
    from agent.local.formats import FIELDS as REVIEW,TOOLS
    obj=parse(raw,fence=True)
    if kind in ('grammar','plan'):
        if (type(obj)!=dict or set(obj)!={'tool','arg'} or obj['tool'] not in TOOLS
            or type(obj['arg'])!=str):raise Invalid('plan')
    elif kind=='cite':
        if type(obj)!=list or len(obj)>8 or any(type(s)!=str for s in obj):raise Invalid('cite')
    elif kind in ('review','edits'):
        review=kind=='review'
        key,keys=('issues',REVIEW) if review else ('edits',('op','old','new','reason'))
        if (type(obj)!=dict or set(obj)!=({'status','issues'} if review else {'edits'})
            or type(obj[key])!=list or len(obj[key])>(6 if review else 8)):raise Invalid('fields')
        if review and (obj['status'] not in ('clean','issues','unknown') or bool(obj[key])!=(obj['status']=='issues')):
            raise Invalid('status')
        if not review and not obj[key]:raise Invalid('empty')
        converted=[]
        for row in obj[key]:
            if small and type(row)==list:
                if len(row)!=len(keys) or not all(type(x)==str for x in row):raise Invalid('compact')
                row=dict(zip(keys,row))
            if type(row)!=dict or set(row)!=set(keys) or any(type(v)!=str for v in row.values()):raise Invalid('fields')
            if review:
                if not all(v.strip() for v in row.values()) or row['severity'] not in ('Critical','Major','Minor','Suggestion'):
                    raise Invalid('issue')
            elif row['op'] not in ('create','insert','replace','delete_range') or not row['reason'].strip():
                raise Invalid('operation')
            converted.append(row)
        obj[key]=converted
    else:raise Invalid('unknown_schema')
    return obj
