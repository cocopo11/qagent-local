"""공개 계약의 제한된 부분 문법만 해석한다. 사용자 구현은 실행하지 않는다."""
import ast
import re


# 산술 규칙은 주어, 부호, 피연산자, 서술어까지 완전히 해석한 경우에만 사용한다.
# 대조 구문과 폐기된 규칙도 알려진 문법을 벗어날 때는 현재 규칙으로 추정하지 않는다.
_NUMBER = r'(?:정수|입력값?)(?:에서|에|을|를)?'
_UNIT = r'[+-]?1(?:을|만큼)?'
_OLD_VALUE = _UNIT + r'(?:더한|뺀)값'
_RETIRED = _NUMBER + _OLD_VALUE + r'을반환하던규칙은(?:폐기|철회)했다\.'
_END = (r'(?:더한|뺀)값을반환(?:한다|해야한다|합니다)'
        r'|더한다|더해야한다|뺀다|빼야한다|(?:차감|증가|감소)(?:한다|시킨다|해야한다)')
_ARITHMETIC = re.compile(
    rf'(?:{_RETIRED})?(?:현재는)?{_NUMBER}(?:{_OLD_VALUE}이아니라)?'
    rf'(?P<sign>[+-]?)1(?:을|만큼)?(?P<action>{_END})'
)
_SUFFIX = (r'(?:첫(?:번째)?|최초)(?:콜론|:)(?:이후|뒤)의?(?:모든)?내용을'
           r'(?:값으로)?(?:보존|반환)하고')
_ABSENT = r'(?:콜론이?|구분자가?)없으면'
_VALUE = r'(?:빈(?:값|문자열)|원본(?:전체)?)'
_PARTITION = re.compile(
    rf'(?:기존에는{_ABSENT}{_VALUE}[을를]반환했으나새요구사항은)?'
    rf'(?P<suffix>{_SUFFIX})?{_ABSENT}(?P<value>{_VALUE})[을를]'
    r'반환(?:한다|합니다|하는것이다|하는계약만검토해줘)'
)


def requirements(text):
    """일부만 일치하는 문장은 보류한다. 부호와 문장 경계는 보존한다."""
    compact = ''.join(text.split()).replace('−', '-').removesuffix('.')
    rule = _ARITHMETIC.fullmatch(compact)
    if rule:
        magnitude = -1 if rule['sign'] == '-' else 1
        direction = 1 if rule['action'].startswith(('더', '증가')) else -1
        return {'number': True, 'delta': {magnitude * direction}}
    rule = _PARTITION.fullmatch(compact)
    if rule:
        absent = 'original' if rule['value'].startswith('원본') else 'empty'
        return dict(absent={absent}, suffix=bool(rule['suffix']))
    return {}


def contract(source,line,request,item):
    tree=ast.parse(source)
    for fn in tree.body:
        if not isinstance(fn,ast.FunctionDef) or fn.decorator_list or not fn.lineno<=line<=fn.end_lineno:
            continue
        args=fn.args
        if len(args.args)!=1 or args.posonlyargs or args.vararg or args.kwarg or args.kwonlyargs:continue
        param=args.args[0].arg
        annotation=ast.unparse(args.args[0].annotation) if args.args[0].annotation else None
        doc=ast.get_docstring(fn) or ''
        body=fn.body[1:] if doc else fn.body
        if len(body)!=1 or type(body[0])!=ast.Return or body[0].lineno!=line:continue
        val=body[0].value
        neutral = not request.strip() or re.fullmatch(
            r'(?:[a-zA-Z_][\w.]*|공개|동작과?|문서|계약|구현을?|코드|결함|오류|위반과?|반례를?|비교|리뷰|검토|확인|해줘|해주세요|[ .])+',
            request.strip())
        public=requirements(doc if neutral and doc else request)
        if not public or (doc and requirements(doc)!=public):
            return None
        def matches(expr):
            return ast.dump(val)==ast.dump(ast.parse(expr,mode='eval').body)
        if 'absent' in public and annotation in (None,'str'):
            for index in range(3):
                if not matches(f'{param}.partition(":")[{index}]'):continue
                original='original' in public['absent']
                inputs=['hello','']+(['a:b:c',':'] if public.get('suffix') else [])
                for field in inputs:
                    i=field.find(':')
                    expected=(field if original else '') if i<0 else field[i+1:]
                    actual=field.partition(':')[index]
                    if actual!=expected:
                        return 'verified',f'문자열 {field!r} · 계약 {expected!r} · 정적 결과 {actual!r}'
                if (index==2 and public.get('suffix') and not original and
                    re.search(r'구분|콜론|분리|빈 문자열|partition|hello|a:b:c',item.get('summary','')+' '+item.get('condition',''))):
                    return 'refuted','str.partition의 세 번째 값은 첫 구분자 뒤 전체이며 미발견 시 빈 문자열입니다.'
        if public.get('number') and 'delta' in public and annotation in (None,'int'):
            expected=next(iter(public['delta']))
            for op,delta in (('+',1),('-',-1)):
                if matches(f'{param}{op}1'):
                    if delta!=expected:
                        return 'verified',f'정수 4 · 공개 계약 {4+expected} · 정적 결과 {4+delta}'
                    if re.search('반환|연산|증가|감소|더하|빼',item.get('summary','')):
                        return 'refuted','정수 입력에 대한 반환식과 공개 계약이 일치합니다.'
    return None


def assess(item,source,request,observations=()):
    proof=item['proof']
    status,note='held','공개 계약과 반례 대조 필요'
    if proof['location']:
        try:
            result=contract(source,proof['line'],request,item)
        except (ValueError,SyntaxError,RecursionError,TypeError):
            result=None
        code=item['code'].replace(' ','')
        if result:
            status,note=result
        elif re.search('반례가 성립하지 않|반례 없음',item['condition']):
            status,note='refuted','응답 자체가 반례를 철회했습니다.'
        elif 'zip(' in code and 'strict=' not in code and re.search('zip이 .*자동 채',item['actual']) and not re.search(r'\bzip\s*=|import .*zip|def zip',source):
            status,note='refuted','내장 zip은 짧은 쪽에서 멈추며 빈 값을 채우지 않습니다.'
        elif any((proof['path'],proof['line']) in row['frames'] for row in observations):
            note='만료되지 않은 원본 실패 프레임 일치 · 원인 대조 필요'
    proof['semantic']={'verified':'정적 계약 위반','refuted':'반례 반박','held':'미검증'}[status]
    item.update(judgment=status,check=note,verification={'verified':'계약 위반 확인','refuted':'지적 반박','held':'추가 확인 후보 · 의미 미검증'}[status]+' · '+note)
    return status
