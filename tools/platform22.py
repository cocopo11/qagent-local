"""Build the Windows host separately from Linux on an offline builder."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]
EXT=ROOT/'vscode'
WIN_FILES={'agent/'+name+'.py' for name in (
    '__init__ version windows why why_flow why_rules why_sequence why_values why_graph '
    'win_review win_evidence win_git repository/git execution win_proposal win_examples win_isolate win_model win_attach win_guard win_diagnose win_pdh model_catalog pinned win_catalog win_install win_project '
    'verification/__init__ verification/sandbox verification/worker '
    'repository/__init__ repository/index repository/graph repository/parser repository/explorer').split()}
WIN_JS=('windows','winHost','winModel','winRecovery','winGpu','winAI','winReview','execution')
COMMANDS={'open':'대화 열기','doctor':'설치 진단','why':'왜 이렇게 구현했나요?',
          'whyFile':'현재 파일 구현 이유','whyGit':'Git 변경 이유 보기','whyDiff':'두 파일 변경 설명',
          'whyProposal':'수정안 변경 설명','reviewFiles':'여러 파일 리뷰','gitReview':'Git 변경 리뷰',
          'explain':'현재 함수 설명','calls':'호출 관계','impact':'변경 영향',
          'search':'파일·함수 검색','index':'색인 갱신','diff':'두 파일 비교',
          'enableExecution':'모델 실행 허용','disableExecution':'모델 실행 차단','revoke':'전송 철회 및 세션 종료'}


def metadata(package):
    data=deepcopy(package)
    data.update(main='./dist/windows.js',
        description='Windows에서 Python 구현 이유를 한국어로 확인하고 선택한 로컬 모델로 함수 리뷰와 수정안을 받아 검토하세요.',
        keywords=['Python','한국어','Explain Why','Windows','AST','code navigation','offline'],
        categories=['Other'])
    for key in ('scripts','devDependencies'):
        data.pop(key,None)
    c=data['contributes']
    c.pop('submenus',None)
    c['commands']=[dict(command='qagentLocal.'+k,title=v,category='QAgent') for k,v in COMMANDS.items()]
    c['menus']={'editor/context':[dict(command='qagentLocal.'+op,group='navigation@'+str(i),
        when='resourceScheme == file && resourceExtname == .py && isWorkspaceTrusted') for i,op in enumerate(['why','whyFile','calls','impact'])]}
    permission='qagentLocal.allowModelExecution'
    c['configuration']['properties']={permission:c['configuration']['properties'][permission],'qagentLocal.explanationLevel':{
        'type':'string','default':'developer','scope':'machine','enum':['developer','beginner','brief','advanced'],
        'description':'Windows 정적 분석의 설명 수준입니다.'}}
    return data


def build():
    package=metadata(json.loads((EXT/'package.json').read_bytes()))
    version=package['version']
    if 'VERSION = "'+version+'"' not in (ROOT/'agent/version.py').read_text():
        raise ValueError('엔진 버전')
    with tempfile.TemporaryDirectory() as temp:
        stage=Path(temp)
        def put(name,b):
            file=stage/name
            file.parent.mkdir(parents=True,exist_ok=True)
            file.write_bytes(b)
        def encode(x):
            return (json.dumps(x,indent=2,sort_keys=True)+'\n').encode()
        put('package.json',encode(package))
        for f in ('LICENSE','README.md','CHANGELOG.md','SUPPORT.md','THIRD_PARTY_NOTICES.md',
                  'media/agent.svg','media/icon.png','dist/portfolio.json',*('dist/'+n+'.js' for n in WIN_JS)):
            if (EXT/f).resolve()!=EXT/f:raise ValueError(f)
            put(f,(EXT/f).read_bytes())
        files={}
        for k in sorted(WIN_FILES):
            if (ROOT/k).resolve()!=ROOT/k:raise ValueError(k)
            b=(ROOT/k).read_bytes()
            compile(b,k,'exec')
            files[k]=sha256(b).hexdigest()
            put('engine/'+k,b)
        manifest=encode(dict(version=version,target='win32-x64',python=['3.12','3.13','3.14'],files=files))
        put('engine/manifest.json',manifest)
        put('dist/builtin.json',encode(dict(version=version,digest=sha256(manifest).hexdigest())))
        put('.vscodeignore',b'**/*\n!LICENSE\n!README.md\n!SUPPORT.md\n!THIRD_PARTY_NOTICES.md\n!CHANGELOG.md\n!package.json\n!media/**\n!engine/**\n!dist/**\n')
        name=f'qagent-local-win32-x64-{version}.vsix'
        subprocess.run(['node',EXT/'node_modules/@vscode/vsce/vsce','package','--no-dependencies',
                        '--pre-release','--target','win32-x64'],cwd=stage,check=True)
        from product19 import inspect
        inspect(stage/name,ROOT)
        dest=EXT/name
        if dest.is_symlink():raise ValueError('출력 링크 차단')
        dest.write_bytes((stage/name).read_bytes())


if __name__=='__main__':
    build()
