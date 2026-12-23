"""대상 프로젝트와 독립적으로 실행하는 로컬 분석 CLI."""
import argparse
from collections import Counter
import json
import os
import re
import sqlite3
import subprocess
import sys

from .context import BUDGETS, SYSTEM, context
from .explorer import Limits
from .git import git_info, unavailable
from .graph import dependencies, references, impact
from .index import Repository
from .search import search, symbols

COMMANDS = {
    'index':'증분 인덱스 갱신', 'overview':'프로젝트 구조 요약', 'tree':'허용된 파일 트리',
    'search':'코드 검색', 'symbol':'정확한 정의 검색', 'references':'참조와 호출 위치',
    'dependencies':'외부·내부 관계와 순환 후보', 'impact':'역참조와 변경 영향 후보',
    'context':'예산 내 코드 미리보기', 'git-status':'브랜치, 변경 상태와 최근 커밋', 'diff':'Git 변경 내용',
}
MODES = ('intent','keyword','file','literal','regex','function','class','method','definition','reference',
         'import','call','inherit')
LABELS = dict(warnings='경고',excluded_changes='제외한 변경',exclusion_reasons='제외 사유',review_coverage='검토 범위',complete='전체 확인',name='이름', git='Git', files='파일', directories='디렉터리', languages='언어', lines='행',
              entry='진입점 후보', config='설정', manifest='의존성 파일', test='테스트 후보', symbols='심볼',
              relations='관계', scan='탐색', excluded='제외', errors='오류', framework_candidates='프레임워크 후보',
              staged='스테이징 변경', unstaged='작업 트리 변경', untracked='미추적', commits='최근 커밋',
              branch='브랜치', diff='변경', candidates='영향 후보', cycles='순환 후보', incoming='참조',
              outgoing='의존', callers='호출자', definitions='정의', confidence='근거', added='신규', modified='수정',
              deleted='삭제', renamed='이름 변경', reused='재사용', relinked='관계 갱신', seconds='소요 초',
              size_bytes='인덱스 바이트', omitted='제외', visited='확인', truncated='탐색 중단', preview='문맥',
              measurement='측정', total='총 토큰', reserved='예약', code_tokens='코드 토큰', budget='예산',
              message='안내', repository_id='저장소 ID', schema='버전', renames='이동 후보',
              engine='검색 엔진', hits='검색 결과', user='사용자', system='시스템', overhead='기타 예약',
              output='출력', path='경로', evidence='근거', language='언어', error='오류')


class CliParser(argparse.ArgumentParser):
    def error(self, message):
        if '--json' in sys.argv:
            print(json.dumps(dict(error='명령 또는 옵션 오류. 도움말은 --help로 확인하세요.'), ensure_ascii=False))
            self.exit(2)
        super().error(message)


def parser():
    cli = CliParser(prog='qagent', description='로컬 저장소 읽기 전용 분석기', epilog='모델과 설명은 qagent provider --help를 참고하세요.')
    sub = cli.add_subparsers(dest='command', required=True)
    for name, desc in COMMANDS.items():
        p = sub.add_parser(name, help=desc, description=desc)
        if name in ('index','overview','tree'):
            p.add_argument('path', nargs='?', help='분석 경로')
        elif name not in ('git-status','diff'):
            p.add_argument('query', help='검색어, 이름, 경로 또는 요청')
        p.add_argument('-p','--project', default='.', help='대상 프로젝트 (기본은 현재 디렉터리)')
        p.add_argument('--json', action='store_true', help='JSON 출력')
        p.add_argument('--max-files', type=int, default=Limits.max_files, help='최대 탐색 파일 수')
        p.add_argument('--max-bytes', type=int, default=Limits.max_bytes, help='파일당 바이트 한도')
        p.add_argument('--exclude', action='append', default=[], help='추가 제외 패턴, 반복 가능')
        p.add_argument('--limit', type=int, default=30, help='검색·변경 결과 최대 수')
        if name == 'index':
            p.add_argument('--rebuild', action='store_true', help='기존 인덱스를 트랜잭션 안에서 재구축')
            p.add_argument('--verify', action='store_true', help='시간 지문이 같아도 전체 해시 재확인')
        if name == 'search':
            p.add_argument('--mode', choices=MODES, default='keyword', help='검색 방식')
            p.add_argument('--timeout',type=float,default=5,help='행 검색 전체 제한 초')
            p.add_argument('--no-rg', action='store_true', help='행 검색 시 Python 사용')
        if name == 'references':
            p.add_argument('--kind', choices=('call','reference','inherit','import'), help='관계 종류')
        if name == 'symbol':
            p.add_argument('--kind', choices=('function','class','method','global','module'), help='심볼 종류')
        if name == 'context':
            p.add_argument('--range',action='append',default=[],help='상대경로:시작-끝')
            p.add_argument('--file', action='append', default=[], help='프로젝트 상대 경로, 반복 가능')
            p.add_argument('--budget', type=int, choices=BUDGETS, default=4096, help='총 문맥 예산')
            p.add_argument('--output', type=int, default=256, help='출력 예약 토큰')
            p.add_argument('--overhead', type=int, default=0, help='템플릿 등 추가 예약 토큰')
            p.add_argument('--system', default=SYSTEM, help='토큰 계산용 시스템 지시문')
            p.add_argument('--symbol', action='append',default=[],help='명시적 심볼')
            p.add_argument('--batch',type=int,default=1,help='변경 배치 번호')
            modes=p.add_mutually_exclusive_group()
            for flag,mode in [('changes','all'),('staged','staged'),('unstaged','unstaged')]:
                modes.add_argument('--'+flag,dest='selection',action='store_const',const=mode,help='변경 검토 범위')
            modes.add_argument('--no-git', action='store_true', help='Git 변경 후보 제외')
        if name in ('git-status', 'diff'):
            p.add_argument('--file', help='파일별 이력과 상태를 볼 상대 경로')
        if name == 'diff':
            scope=p.add_mutually_exclusive_group()
            scope.add_argument('--unstaged',action='store_true',help='작업 트리 변경만')
            scope.add_argument('--staged', action='store_true', help='스테이징된 패치만 표시')
    return cli


def execute(args):
    op, limit = args.command, args.limit
    if limit < 1:
        raise ValueError('결과 한도는 양수여야 합니다.')
    limits = Limits(args.max_bytes, args.max_files, tuple(args.exclude))
    with Repository(getattr(args,'path',None) or args.project, limits=limits) as repo:
        try:
            summary = repo.update(getattr(args,'rebuild',False), getattr(args,'verify',False))
        except ValueError as exc:
            if op in ('git-status','diff','context') and '탐색 한도' in str(exc):
                return dict(unavailable('탐색 한도 초과'),needs_more_review=True)
            raise
        if op == 'index':
            return summary
        if op == 'overview':
            return repo.overview()
        if summary['scan']['truncated'] and op not in ('context','diff','git-status'):
            raise ValueError('탐색이 중단되었습니다. --max-files를 늘리세요.')
        if op == 'tree':
            return repo.tree()
        if op == 'search':
            return search(repo, args.query, args.mode, limit, not args.no_rg,args.timeout)
        if op == 'symbol':
            return symbols(repo.db, args.query, args.kind, limit)
        if op == 'references':
            return references(repo.db, args.query, args.kind, limit)
        if op == 'dependencies':
            return dependencies(repo.db, args.query, limit)
        if op == 'impact':
            return impact(repo.db, args.query, limit)
        if op == 'context':
            return context(repo, args.query, args.file, args.budget, args.output, args.system,
                           args.overhead, not args.no_git,args.selection,args.symbol,args.batch,args.range)
        return git_info(repo, op == 'diff', args.file, getattr(args,'staged',False), limit,selection='unstaged' if getattr(args,'unstaged',False) else 'all',soft=True)


def human(value, depth=0):
    indent = '  '*depth
    if isinstance(value, list):
        if not value:
            yield indent+'없음'
        for item in value:
            yield from human(item, depth)
    elif isinstance(value, dict):
        if {'preview','omitted','files','code_tokens'} <= value.keys():
            if 'changes' in value:
                yield f"프로젝트 {value['project']} · {value['review_coverage']} · 배치 {value['batch']}/{value['batch_count']}"
                yield f"구간 {value['included_hunks']}/{value['total_hunks'] if value['total_hunks'] is not None else '미확인'} · 추가 검토 {'필요' if value['needs_more_review'] else '불필요'}"
                ratio=value['hunk_coverage']
                yield '변경 구간 포함률 '+(f'{ratio:.1%}' if ratio is not None else '산정 불가')
                for h in value['changes']:
                    yield f"{h['path']} {h['area']} L{h['old_start']}-{h['old_end']} → L{h['new_start']}-{h['new_end']}  "+', '.join(sorted({s.get('qualified',s.get('name')) for s in h['symbols']}))
                    if h['related_tests']:
                        yield '관련 테스트 '+', '.join(h['related_tests'])
            summary = {k:v for k,v in value.items() if k not in ('preview','files','omitted','changes')}
            yield from human(summary,depth)
            for path,ranges in value['files'].items():
                yield path
                for r in ranges:
                    yield f"  L{r['start']}-{r['end']}  {r['reason']} · {r['tokens']}토큰"
            counts = Counter(item['reason'] for item in value['omitted'])
            if counts:
                yield '제외  '+', '.join(f'{k} {v}건' for k,v in counts.items())
            yield '\n'+value['preview']
        elif {'qualified','signature','kind','start','end','docstring','path'} <= value.keys():
            yield indent+f"{value['path']} L{value['start']}-{value['end']}  {value['qualified']} ({value['kind']})"
            if value['signature']:
                yield indent+'  '+value['signature']
            if value['docstring']:
                yield indent+'  '+value['docstring'].splitlines()[0][:150]
        elif {'caller','line','target','name','kind','origin','confidence','path'} <= value.keys():
            yield indent+f"{value['path']} L{value['line']}  {value['caller']} → {value['target'] or value['name']}  ({value['kind']} · {value['origin']} · {value['confidence']})"
        elif {'excerpt','path','line'} <= value.keys():
            yield indent+f"{value['path']} L{value['line']}  "+value['excerpt'].replace('\n',' ')
        elif {'patch','area','path'} <= value.keys():
            yield indent+LABELS[value['area']]+'  '+value['path']+'\n'+value['patch']
        elif {'commit','date','subject'} <= value.keys():
            yield indent+value['commit'][:12]+'  '+value['date']+'  '+value['subject']
        elif {'change','path'} <= value.keys():
            yield indent+value['change']+'  '+value['path']
        elif 'path' in value and 'evidence' in value:
            yield indent+value['path']+'  '+value['evidence']
        elif {'via','depth','path','kind'} <= value.keys():
            yield indent+f"{value['depth']}단계  {value['path']} ← {value['via']} ({value['kind']})"
        else:
            for k,v in value.items():
                label = LABELS.get(k,k)
                if isinstance(v,(dict,list)):
                    yield indent+label
                    yield from human(v,depth+1)
                elif isinstance(v, bool):
                    yield indent+label+'  '+('예' if v else '아니요')
                else:
                    yield indent+label+'  '+str(v if v is not None else '없음')
    else:
        yield indent+str(value)


def tree(paths):
    previous = []
    for path in paths:
        parts = path.split('/')
        for i, node in enumerate(parts):
            if parts[:i+1] != previous[:i+1]:
                yield '  '*i+node+('/' if i < len(parts)-1 else '')
        previous = parts


def main():
    if sys.argv[1:2]==['provider']:
        from agent.provider_cli import main as provider
        return provider(sys.argv[2:])
    if sys.argv[1:2] == ['stdio']:
        from agent.ide.stdio import main as serve
        return serve(sys.argv[2:])
    args = parser().parse_args()
    try:
        result = execute(args)
        if args.json:
            print(json.dumps(result,ensure_ascii=False))
        else:
            lines = tree(result) if args.command == 'tree' else human(result)
            print(re.sub(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]', '�', '\n'.join(lines)))
        sys.stdout.flush()
    except BrokenPipeError:
        # 출력 소비자가 먼저 닫은 경우만 처리한다. rg 입력 파이프의 SIGPIPE는 Python에 맡긴다.
        with open(os.devnull, 'w') as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())
        return 0
    except (OSError, sqlite3.Error, ValueError, subprocess.SubprocessError) as exc:
        msg = str(exc) if type(exc) is ValueError else '안전하게 처리할 수 없습니다. 경로·권한·저장 공간과 SQLite FTS5 지원을 확인하세요.'
        print(json.dumps(dict(error=msg),ensure_ascii=False) if args.json else '오류  '+msg,
              file=sys.stdout if args.json else sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
