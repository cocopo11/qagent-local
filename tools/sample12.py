"""전용 새 폴더에만 Git 합성 프로젝트를 만든다. 대상의 코드를 가져오거나 실행하지 않는다."""
from pathlib import Path
import subprocess
import tempfile
import sys

CASES={
 'backend': {'store.py':'def total(items):\n    return len(items)\n',
             'handler.py':'from store import total\nfrom service import inc\n\ndef handle(items):\n    return inc(total(items))\n'},
 'rest': {'routes.py': 'from service import inc\n\ndef post_counter(payload):\n    return {"count": inc(payload["count"])}, 201\n'},
 'pipeline':{'clean.py':'from service import inc\n\ndef clean(rows):\n    return [inc(int(x)) for x in rows if x.strip()]\n'},
 'billing':{'account.py':'from service import inc\n\nclass Account:\n    def credit(self, points):\n        return inc(points)\n'},
 'git':{'prices.py':'from service import inc\n\ndef quote(n):\n    return inc(n)\n'},
 'regression':{'batch.py':'from service import inc\n\ndef convert(n):\n    return inc(n)\n'},
 'editor':{'참고 문서.py':'from service import inc\n\ndef current(n):\n    return inc(n)\n'}
}
SOURCE='def inc(x):\n    """정수에 1을 더한 값을 반환한다."""\n    return x - 1\n'
TEST='import unittest\nfrom service import inc\n\nclass TestCounter(unittest.TestCase):\n    def test_contract(self):\n        self.assertEqual(inc(4), 5)\n'


def git(path,*args):
    return subprocess.check_output(['/usr/bin/git','-c','user.name=QA','-c','user.email=sample@example.invalid',
        '-c','core.hooksPath=/dev/null','-c','core.autocrlf=false',*args],cwd=path,stderr=subprocess.PIPE,
        env=dict(PATH='/usr/bin:/bin',HOME=str(path),GIT_CONFIG_GLOBAL='/dev/null',GIT_CONFIG_NOSYSTEM='1'))


def create(base,case='backend',raw=None):
    root=Path(tempfile.mkdtemp(dir=base,prefix='qa12-'))/('한글 개발 '+case)
    root.mkdir()
    (root/'tests').mkdir()
    (root/'.qagent-sample').write_bytes(b'qagent-synthetic-v12\n')
    for name,text in CASES[case].items():
        (root/name).write_text(text)
    (root/'test_public.py').write_text(TEST)
    (root/'service.py').write_text(SOURCE.replace('x - 1','x + 1'))
    git(root,'init','-q')
    git(root,'add','.')
    git(root,'commit','-qm','initial')
    if case=='git':
        (root/'prices.py').write_text(CASES[case]['prices.py']+'\n# staged\n')
        git(root,'add','prices.py')
    (root/'service.py').write_bytes(raw or SOURCE.encode())
    return root


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument('--case',choices=CASES,default='backend')
    p.add_argument('--drive',action='store_true',help='설치본 runs 아래에 새 합성 프로젝트 생성')
    args=p.parse_args()
    parent=Path(__file__).resolve().parents[1]/'runs' if args.drive else Path('/tmp')
    if parent.is_symlink():
        sys.exit('링크 경로 차단')
    parent.mkdir(exist_ok=True)
    print(create(parent,args.case))
