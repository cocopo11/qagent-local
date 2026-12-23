"""리뷰와 제안이 공유하는 대상 목록. 조사와 뒤따르는 술어를 절 단위로 결합한다."""
from dataclasses import dataclass,field
import re
from agent.repository.explorer import safe_relative

PATH=re.compile(r'(?<![\w./-])((?:(?<=\x60)[\w./ -]+(?=\.py\x60)|[\w./-]+)\.(?:pyi?|tsx?|jsx?|md|json|ya?ml|go|rs|java|toml|cpp|sh))(?![a-zA-Z0-9_])')
NEG=(r'(?:금지|제외|빼고|말고|포함하지\s*않|그대로\s*(?:두|둬|놔|유지)|유지(?:한\s*채(?:로)?|하고|해|하자|한다|[.,]|$)|'
     r'(?:건드리|건들|바꾸|수정하|변경하|손대|추가하|삭제하)지\s*(?:말|마|않)|(?:수정|변경|추가|삭제)\s*금지|'
     r'건드리면\s*안|읽기\s*전용|읽기만|참고만|조회만)')
NEG_STAGE=r'스테이징\s*(?:하지\s*않|안\s*한)|(?:아직\s*)?stage에\s*올리지\s*않'
ROLE=r"""[\s'"`은는을를만의에]*(?:(?:절대로|절대|전혀|그대로만)\s*)?"""
RANGE=re.compile(r'\s*(?::\s*(\d+)(?:\s*-\s*(\d+))?|L(\d+)(?:\s*-\s*L?(\d+))?|의\s*(\d+)행(?:부터\s*(\d+)행)?)',re.I)
MORE=re.compile(r'\s*(?:,|와|과|및)\s*L?(\d+)\s*-\s*L?(\d+)')


def language(q):
    def mask(m):
        text=m[0][1:-1]
        tail=q[m.end():]
        literal=re.match(r'\s*(?:라는(?!\s*(?:함수|메서드|클래스))|문자열|문구|텍스트|값|[을를]\s*(?:출력|반환|표시|인쇄|저장))',tail)
        if not literal and ' ' in text and re.fullmatch(r'[\w./ -]+\.py',text):
            return '`'+text+'`'
        if not literal and (PATH.fullmatch(text) or (re.fullmatch(r'[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:\(\))?',text,re.ASCII)
                and (m[0].startswith('`') or re.match(r'\s*(?:라는|함수|클래스|메서드|부분|쪽|로직|내부|만|수정|변경|의|은|는|을|를|에)',tail)))):
            return ' '+text+' '
        if not literal and re.match(r'\s*(?:(?:함수|메서드|클래스|로직|부분|쪽|내부)\s*)?만\s*(수정|변경|고쳐)',tail):
            raise ValueError('인용한 대상의 파일·심볼 또는 행 범위를 확인하세요.')
        return ' '*len(m[0])
    return re.sub(r"""\x60\x60\x60[\s\S]*?\x60\x60\x60|`[^`]*`|"[^"]*"|'[^']*'""",mask,q)


def words(q):
    return PATH.sub(' ',language(q))


def polarity(tail):
    return bool(re.match(ROLE+NEG,tail))


def mentions(items):
    """연결 조사로 나열된 이름에 바로 뒤의 한 술어만 전파한다."""
    pending=[]
    for i,(name,tail) in enumerate(items):
        pending.append(name)
        if re.fullmatch(r'[\s,와과및]+',tail) and tail.strip():
            continue
        if re.match(r'\s*중(?:에서)?\s',tail) and i+1<len(items) and polarity(items[i+1][1]):
            for item in pending:
                if item!=items[i+1][0]:
                    yield item,''
        elif not re.match(r'\s*중(?:에서)?\s',tail):
            for item in pending:
                yield item,tail
        pending=[]
    for item in pending:
        yield item,''


@dataclass
class Constraints:
    include:list=field(default_factory=list)
    exclude:list=field(default_factory=list)
    reference:list=field(default_factory=list)
    forbid:list=field(default_factory=list)
    no_tests:bool=False
    new_only:bool=False
    existing_only:bool=False
    conflict:bool=False
    directories:list=field(default_factory=list)
    denied_dirs:list=field(default_factory=list)
    ranges:list=field(default_factory=list)
    blocked_ranges:list=field(default_factory=list)


def paths(q):
    q=language(q)
    c=Constraints()
    text=words(q)
    c.no_tests=bool(re.search(r'테스트\s*(?:파일)?'+ROLE+NEG,text))
    c.new_only=bool(re.search(r'기존\s*파일'+ROLE+NEG,text))
    c.existing_only=bool(re.search(r'새(?:로운)?\s*파일'+ROLE+'(?:만들지|'+NEG+')|기존 파일에만',text))
    for d in re.finditer(r'([\w./-]+)\s+(?:디렉터리|폴더)',q):
        dest=c.denied_dirs if polarity(q[d.end():]) else c.directories
        dest.append(safe_relative(d[1].rstrip('/')))
    matches=list(PATH.finditer(q))
    entries=[]
    for i,m in enumerate(matches):
        p=safe_relative(m[1])
        tail=q[m.end():matches[i+1].start() if i+1<len(matches) else len(q)].lstrip('`')
        if span:=RANGE.match(tail):
            a,b,c1,d,e,f=span.groups()
            lo=int(a or c1 or e)
            intervals=[(p,lo,int(b or d or f or lo))]
            tail=tail[span.end():]
            while extra:=MORE.match(tail):
                intervals.append((p,int(extra[1]),int(extra[2])))
                tail=tail[extra.end():]
            if re.match(r'[A-Za-z0-9]|\s*(?:[-~:–]|,\s*L?\d|부터|\.\.)',tail) or any(not 1<=x<=y for _,x,y in intervals):
                raise ValueError('행 범위를 확인하세요.')
            if polarity(tail):
                c.blocked_ranges.extend(intervals)
            else:
                c.ranges.extend(intervals)
            c.include.append(p)
        elif re.match(r'\s*(?::|#L|L\s*\d|(?:의\s*)?\d+\s*(?:줄|행|[-~])|\[\d)',tail):
            raise ValueError('행 범위는 파일.py:시작-끝 형식으로 지정하세요.')
        else:
            entries.append((p,re.sub('^\\s*파일','',tail)))
    # 명시적으로 한정한 묶음만 변경 대상으로 삼는다. 해석하지 못한 앞 절도 확대하지 않는다.
    exclusive=set()
    for p,tail in mentions(entries):
        if not polarity(tail) and (re.match(r'\s*(?:파일)?\s*(?:만|에\s*한(?:해|해서)|에\s*한정)',tail)
                or re.search(r'오직\s*`?'+re.escape(p)+r'(?![a-zA-Z0-9_])',q)):
            exclusive.add(p)
        if polarity(tail):
            c.forbid.append(p)
            (c.exclude if re.match(ROLE+'(?:제외|빼고|말고|포함하지)',tail) else c.reference).append(p)
        else:
            c.include.append(p)
    if exclusive:
        c.forbid.extend(p for p in c.include if p not in exclusive)
        c.include=[p for p in c.include if p in exclusive]
    c.conflict=bool(set(c.include)&set(c.forbid))
    for name in ('include','exclude','forbid','reference'):
        setattr(c,name,list(dict.fromkeys(getattr(c,name))))
    return c


def versions(q):
    q=words(q)
    work=bool(re.search(NEG_STAGE+'|unstaged|작업 트리|작업트리',q,re.I))
    staged=bool(re.search(r'(?<![a-z])staged|스테이징|커밋 준비가 된',re.sub(NEG_STAGE,'',q,flags=re.I),re.I))
    return staged,work
