"""식별자·구문·호출 그래프와 어휘로 파일을 정렬한다. 임베딩은 쓰지 않는다."""
import ast
from collections import defaultdict
import re
from .search import keywords

LEXICON={
    '오류 에러':'error raise invalid exception', '예외':'except catch error exception raise',
    '검증 검사 유효':'validate verify valid check schema', '입력':'input payload parse',
    '저장 기록 영속':'save store persist write insert commit', '진입 시작 기동':'main startup boot run',
    '설정 환경':'config configuration settings env environ', '읽 로딩 불러':'read load get',
    '요청':'request dispatch route handler endpoint', '흐름 처리':'handle process pipeline dispatch',
    '재시도 재전송':'retry retries backoff attempt attempts', '실패':'failure failed except error',
    '테스트 시험':'test assert unittest spec', '로그':'log logging logger',
    '인증 로그인':'auth authenticate login verify', '권한':'authorize permission access',
    '평가 채점':'evaluate grade score', '검색':'search lookup find', '학습':'train fit',
    '생성':'generate create', '초기화':'init setup', '파싱':'parse decode',
    '추론':'inference predict', '취소':'cancel abort', '시간 제한':'timeout deadline limit',
    '캐시':'cache memoize', '삭제 제거':'delete remove clear', '변환':'convert transform normalize',
    '연결':'connect connection client', '비동기':'async await', '종료':'close shutdown stop',
    '대기열 큐':'queue enqueue dequeue', '중복':'duplicate dedup unique',
}


def tokens(text):
    return set(re.findall('[a-z]+|[가-힣]+',re.sub('([a-z])([A-Z])',r'\1 \2',text).lower()))


def rank(repo,query,limit=12):
    words=set(re.findall(r'[A-Za-z][A-Za-z_0-9]*',query))
    terms={x.lower() for x in words}|tokens(' '.join(words))
    for keys,values in LEXICON.items():
        for key in keys.split():
            if key in query:
                terms.update(values.split())
                terms.add(key)
    if not terms and '구조' not in query:
        return []
    scores={}
    def vote(p,score,line,why):
        if score>scores.get(p,{}).get('score',0):
            scores[p]=dict(path=p,line=line,score=score,reason=why)
    db=repo.db
    for pos,r in enumerate(keywords(db,' '.join(sorted(terms)),40)):
        vote(r['path'],55-pos,r['line'],'문서·주석·코드 BM25')
    for p,entry,test,config in db.execute('SELECT path,entry,test,config FROM files'):
        match=terms & tokens(p)
        if match:
            vote(p,58+len(match)*5,1,'경로')
        if entry and ('main' in terms or '구조' in query):
            vote(p,98,1,'진입점')
        if test and 'test' in terms:
            vote(p,95,1,'테스트')
        if config and 'config' in terms:
            vote(p,77,1,'설정 파일')
    for p,name,line,kind in db.execute("SELECT path,name,start,kind FROM symbols WHERE kind!='module'"):
        overlap=terms & tokens(name)
        if overlap:
            vote(p,120 if name in words else 76+7*len(overlap),line,'식별자 분해')
    if '중복' in query:
        # 대상 코드를 실행하지 않고 선언 이름이 다른 동일 본문도 찾는다.
        groups=defaultdict(list)
        for p, in db.execute("SELECT path FROM files WHERE path LIKE '%.py' AND error IS NULL ORDER BY path LIMIT 256"):
            try:
                tree=ast.parse(repo.body(p))
            except (SyntaxError,RecursionError,ValueError):
                continue
            for fn in ast.walk(tree):
                if isinstance(fn,(ast.FunctionDef,ast.AsyncFunctionDef)) and len(list(ast.walk(fn)))>=10:
                    groups[tuple(ast.dump(x) for x in fn.body)].append((p,fn.lineno))
        for rows in groups.values():
            if len(rows)>1:
                for p,line in rows:
                    vote(p,110,line,'동일 AST 본문 후보')
    seeds=sorted(scores.values(),key=lambda x:(-x['score'],x['path']))[:8]
    for seed in seeds:
        for p,line in db.execute("""SELECT path,line FROM edges WHERE target_path=? AND kind='call'
             UNION SELECT target_path,1 FROM edges WHERE path=? AND kind='call' AND target_path IS NOT NULL
             LIMIT 32""",(seed['path'],seed['path'])):
            if p!=seed['path']:
                vote(p,seed['score']*.67,line,'직접 호출 관계')
    return sorted(scores.values(),key=lambda x:(-x['score'],x['path']))[:limit]
