"""권한과 별개로 사용자가 원하는 동작이 있는지 확인한다."""
import re
from agent.terminal.constraints import words


def objective(request):
    text=words(request)
    if '\n이전 검토 항목 ' in request:
        return True
    if re.search('거부.*허용|허용.*거부|추가.*추가하지|삭제.*삭제하지',text):
        raise ValueError('목표가 충돌합니다. 원하는 동작을 하나로 지정하세요.')
    return bool(re.search(r'거부|검증|검사|예외|오류 처리|에러 처리|타입 힌트|힌트|리팩토링|중복 제거|'
                          r'(?:테스트|함수|클래스|모듈).{0,25}(?:작성|추가|생성|만들)|'
                          r'반환(?:해|하|하도록)|리턴(?:해|하)|더해|더하|빼줘|곱하|나누|정렬|변환|'
                          r'출력하|포맷|공백 제거|정규화|대체|계약과 다|이전 검토 항목|'
                          r'(?:\d+|True|False|None)(?:으)?로\s*(?:수정|바꾸|변경)|'
                          r'시그니처.*유지|다시 작성|다른 방식|범위.*줄여',text))


def require_goal(t,plan,parent):
    if objective(plan.request):
        return plan
    candidates=[]
    pending=t.proposals.pending
    if not parent and pending:
        from dataclasses import replace
        current=plan.authority
        prior=replace(pending.authority,action=current.action,request=current.request,objective=current.objective)
        if prior==current and pending.focus==plan.focus and objective(pending.request):
            return pending
    # 직전 사용자의 같은 대상 요청만 복원한다. 모델의 설명은 목표가 될 수 없다.
    if t.session.history and not parent:
        h=t.session.history[-1]
        if (h.get('project')==plan.project and h.get('stamp')==plan.stamp and not h.get('scope')
                and set(h.get('targets',[]))==set(plan.targets)
                and set(h.get('focus',[]))==set(plan.focus.values())):
            candidates.append(h.get('q',''))
    for old in candidates:
        match=re.search(r'(?:목표|요구사항)\s*[:：]\s*([^\n?]+)',old)
        if match and objective(match[1]):
            from dataclasses import replace
            q=plan.request+'\n직전 사용자 목표 '+match[1]
            return replace(plan,request=q,authority=replace(plan.authority,request=q,objective=q))
    raise ValueError('변경 목표가 불명확합니다. 원하는 동작이나 리뷰 문제 번호를 지정하세요.')
