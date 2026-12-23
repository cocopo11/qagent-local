"""명령 후보를 절 순서로 처리한다. 실행·수정·반영 중 부정된 행위는 재허용하지 않는다."""
from dataclasses import dataclass
import re

ACTION=re.compile('테스트|검사|실행|돌리|돌려|고치|고쳐|수정|변경|적용|반영')
NEG=re.compile('하지(?:마|말|않)|지(?:마|말|않)|아니|금지|보류|취소|나중|잠깐|멈춰|필요없|불필요|없이|안(?:하|해|돼)|미루|미뤄|중지')
INDIRECT=re.compile('뜻|의미|명령어|예시|방법|가능|달라|할까|하는법|할지|한다면|하면|었어|[?]')


@dataclass(frozen=True)
class Decision:
    actions: tuple
    denied: frozenset
    uncertain: bool

    def allows(self,action):
        return action in self.actions and action not in self.denied and not self.uncertain


def decide(query):
    found=[]
    denied=set()
    uncertain=False
    last=None
    for clause in re.split(r'[.,;!\n]|(?=단\s|그런데|하지만|아니,)',query):
        text=re.sub(r'\s+','',clause)
        if not text:continue
        tokens=list(ACTION.finditer(text))
        if not tokens:
            if NEG.search(text) and last:
                denied.add(last)
            continue
        for i,m in enumerate(tokens):
            verb=m[0]
            action='apply' if verb in ('적용','반영') else 'fix' if verb.startswith(('수정','변경','고치','고쳐')) else 'test'
            tail=text[m.end():tokens[i+1].start() if i+1<len(tokens) else len(text)]
            last=action
            found.append(action)
            if NEG.search(tail) or re.search('(?:^|\\s)안\\s*'+verb,clause):
                denied.add(action)
            elif INDIRECT.search(tail):
                uncertain=True
            if action=='test' and tail.startswith('만'):
                denied.add('fix')
            if action=='test' and re.search('코드|제안',tail) and '만' in tail:
                denied.add('test')
    return Decision(tuple(found),frozenset(denied),uncertain)
