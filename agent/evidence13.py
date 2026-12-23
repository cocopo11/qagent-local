"""원문 검증과 의도 분류를 분리한다."""
from dataclasses import dataclass, asdict
import re

TOPICS={'behavior','purpose','choice','algorithm','alternatives','impact','time','space','calls',
        'test','history','document','proposal'}
KINDS={'fact','stated','inferred','unknown'}


@dataclass(frozen=True)
class Evidence:
    source:str
    path:str
    version:str
    line:int
    revision:str

    def __post_init__(self):
        if not self.path or not self.version or not self.revision or self.line<1:
            raise ValueError('근거 버전·위치 누락')


def claim(topic,kind,text,refs=()):
    if topic not in TOPICS or kind not in KINDS:
        raise ValueError('설명 분류 오류')
    if kind!='unknown' and not refs:
        kind='unknown'
    if topic in {'purpose','choice','algorithm','proposal'} and kind in {'fact','stated'}:
        kind='stated' if any(r.source in ('commit','document','proposal') for r in refs) else 'inferred'
    return dict(topic=topic,kind=kind,text=text,evidence=[asdict(r) for r in refs])


def citations(book,row,revision,files):
    text=re.sub(r'```.*?(?:```|\Z)','',row['answer'],flags=re.S)
    from agent.repository.numbering import selected
    links=[]
    items=[]
    # A trailing [E2|verbatim line] belongs to the preceding sentence.
    rows=row.get('candidates',{})
    for part in re.split(r'\n+|(?<=[.!?。])\s+(?!\s*\[E\d+(?:\||\]))',text):
        if not part.strip() or re.match(r'^#{1,6}\s',part):
            continue
        found=list(book.selections(part))
        bad=len(found)<len(re.findall(r'\[F\d+[^]\n]*\|',part))
        for match in re.finditer(r'\[(E\d+)(?:\|([^\n]*?))?\](?=\s|$|[.,，。])',part):
            key,quote=match.groups()
            if key not in rows or quote is not None and quote.strip()!=rows[key]['code'].strip():
                bad=True
                continue
            found.extend(selected(book,rows,[key]))
        local=[]
        unresolved=bool(re.search('확인할 수 없|확인 불가|알 수 없|모르겠',part))
        for proof in found:
            if not proof.get('location') or not proof.get('quote_match'):
                bad=True
            elif not unresolved:
                if not any(link['location']==proof['location'] for link in links):
                    links.append(proof)
                item=asdict(Evidence('code',proof['path'],proof['version'],proof['line'],revision))
                if item not in local:
                    local.append(item)
        status=('확인 불가' if unresolved else '인용 검증 실패' if bad else
                '원문 위치 일치' if local else '근거 부족')
        items.append(dict(text=part,status=status,semantic='미검증',evidence=local))
    states={x['status'] for x in items}
    status='혼합' if len(states)>1 else next(iter(states),'근거 부족')
    refs=[Evidence('code',p['path'],p['version'],p['line'],revision) for p in links]
    return links,dict(status=status,items=items,semantic='미검증',references=list(files),
                      evidence=[asdict(r) for r in refs])
