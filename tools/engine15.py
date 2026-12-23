"""제품 소스 후보 전용 빌더. 리소스 목록은 명시적으로 유지한다."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile

BASE=Path(__file__).resolve().parents[1]


def build():
    home=BASE/'vscode'
    manifest=json.loads((BASE/'tools/product.json').read_bytes())
    version=json.loads((home/'package.json').read_bytes())['version']
    if version!=manifest['version'] or 'VERSION = "'+version+'"' not in (BASE/'agent/version.py').read_text():
        raise ValueError('제품 버전 불일치')
    dest=home/'engine'
    with tempfile.TemporaryDirectory(dir=home) as work:
        stage=Path(work)/'engine'
        for k in manifest['files']:
            p=BASE/k
            if p.resolve()!=p or not p.is_relative_to(BASE) or '..' in p.parts or not (k=='qagent' or k.startswith('agent/') and k.endswith('.py')):
                raise ValueError(k)
            data=p.read_bytes()
            if k.endswith('.py'):compile(data,k,'exec')
            manifest['files'][k]=sha256(data).hexdigest()
            out=stage/k
            out.parent.mkdir(parents=True,exist_ok=True)
            out.write_bytes(data)
        data=(json.dumps(manifest,indent=2,sort_keys=True)+'\n').encode()
        (stage/'manifest.json').write_bytes(data)
        if dest.is_symlink():raise ValueError('링크 대상')
        if dest.exists():
            prev=json.loads((dest/'manifest.json').read_bytes())
            for f in dest.rglob('*'):
                if f.is_symlink() or (f.is_file() and f!=dest/'manifest.json' and
                        sha256(f.read_bytes()).hexdigest()!=prev['files'].get(str(f.relative_to(dest)))):
                    raise ValueError('기존 빌드에서 수정한 자료를 확인하세요.')
            dest.rename(Path(work)/'old')
        stage.rename(dest)
        (home/'dist').mkdir(exist_ok=True)
        examples={n:(BASE/'examples/portfolio'/n).read_text() for n in
                  ('balance.py','batch.py','ledger.py','접수.py','test_batch.py')}
        (BASE/'vscode/dist/portfolio.json').write_text(json.dumps(examples,sort_keys=True)+'\n')
        (home/'dist/builtin.json').write_text(json.dumps(dict(version=version,digest=sha256(data).hexdigest()))+'\n')


if __name__=='__main__':build()
