"""공개 소스에서도 수행하는 버전·배포 목록 검사. 게시 기능은 없다."""
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile
import json
import re
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]


REPO='https://github.com/cocopo11/qagent-local'

def filename(version):
    target='linux-x64-' if tuple(map(int,version.split('.')))>=(0,21,0) else ''
    return f'qagent-local-{target}{version}.vsix'


def check_guides(root,version):
    expected=filename(version)
    for name in ('README.md','vscode/README.md','docs/public/offline.md','docs/public/demo.md','docs/public/release.md'):
        text=(root/name).read_text()
        names=re.findall(r'qagent-local-[^/\s`"\x27<>]*?\.vsix',text,re.I)
        if not names or any(file!=expected for file in names):
            raise ValueError('설치 파일 버전 오류 '+name)
        commands=re.findall(r'--install-extension(?:=|\s+)([^\s`]+)',text)
        if name in ('docs/public/offline.md','docs/public/demo.md') and not commands:
            raise ValueError('설치 명령 누락 '+name)
        for target in commands:
            if Path(target.strip('"\'')).name!=expected:
                raise ValueError('설치 명령 오류 '+name)
    for name in ('vscode/README.md','docs/public/offline.md'):
        text=(root/name).read_text()
        if not all(k in text for k in ('QAGENT_ALLOW_MODEL_EXECUTION','qagentLocal.allowModelExecution','모델 실행 차단')):
            raise ValueError('실행 권한 안내 누락 '+name)


def validate(root=ROOT):
    vs=root/'vscode'
    package=json.loads((vs/'package.json').read_bytes())
    version=package['version']
    lock=json.loads((vs/'package-lock.json').read_bytes())
    if not re.fullmatch(r'\d+\.\d+\.\d+',version) or version!=lock['version'] or version!=lock['packages']['']['version']:
        raise ValueError('잠금 파일 버전 불일치')
    if 'VERSION = "'+version+'"' not in (root/'agent/version.py').read_text():
        raise ValueError('엔진 버전')
    if not (root/'CHANGELOG.md').read_text().split('## ',1)[1].startswith(version+' '):
        raise ValueError('변경 이력')
    if (package['publisher']+'.'+package['name']!='qagent-lab.qagent-local'
            or package['displayName']!='QAgent Local' or package['repository']!={'type':'git','url':REPO,'directory':'vscode'}
            or package['homepage']!=REPO+'#readme' or package['bugs']!={'url':REPO+'/issues'}
            or package['license']!='MIT' or lock['packages']['']['license']!='MIT'
            or lock['packages']['']['devDependencies']!=package['devDependencies']
            or package['extensionKind']!=['workspace']
            or package['scripts']['package']!='npm run compile && vsce package --no-dependencies --pre-release --target linux-x64'):
        raise ValueError('배포 메타데이터 또는 명령')
    for name in ['LICENSE','SUPPORT.md','CHANGELOG.md']:
        if (root/name).read_bytes()!=(vs/name).read_bytes():raise ValueError('문서 동기화 '+name)
    if sha256((root/'LICENSE').read_bytes()).hexdigest()!='38d7cdc0233206f671db991458de8a43f50e0f7856d6eb2682c201c3e664a4b5':
        raise ValueError('MIT 전문 또는 저작권')
    check_guides(root,version)
    return version


def inspect(path,root=ROOT):
    version=validate(root)
    if Path(path).name!=filename(version):raise ValueError('VSIX 대상 파일명')
    with ZipFile(path) as z:
        if len(z.filelist)!=len(set(z.namelist())) or z.testzip():raise ValueError('VSIX CRC')
        meta=json.loads(z.read('extension/package.json'))
        if meta!=json.loads((root/'vscode/package.json').read_bytes()):raise ValueError('패키지 메타데이터')
        doc=ET.fromstring(z.read('extension.vsixmanifest'))
        identity=doc.find('.//{*}Identity')
        if (identity is None or any(identity.get(k)!=v for k,v in dict(Id=meta['name'],Publisher=meta['publisher'],
                Version=version,TargetPlatform='linux-x64').items())
                or doc.findtext('.//{*}License')!='extension/LICENSE.txt'
                or [e.get('Value') for e in doc.findall('.//{*}Property')
                    if e.get('Id')=='Microsoft.VisualStudio.Code.PreRelease']!=['true']):
            raise ValueError('linux-x64 Pre-release 또는 라이선스 매니페스트')
        if z.read('extension/LICENSE.txt')!=(root/'LICENSE').read_bytes():raise ValueError('VSIX MIT')
        examples=json.loads(z.read('extension/dist/portfolio.json'))
        if examples!={p:(root/'examples/portfolio'/p).read_text() for p in
                     ['balance.py','batch.py','ledger.py','접수.py','test_batch.py']}:
            raise ValueError('내장 예제')
        icon=z.read('extension/media/icon.png')
        if (meta.get('icon')!='media/icon.png' or not icon.startswith(b'\x89PNG\r\n\x1a\n')
                or icon[16:24]!=(256).to_bytes(4,'big')*2 or icon!=(root/'vscode/media/icon.png').read_bytes()):
            raise ValueError('대표 아이콘 확인')
        if not meta.get('keywords') or not meta.get('categories'):
            raise ValueError('검색 메타데이터 누락')
        pin=json.loads(z.read('extension/dist/builtin.json'))
        b=z.read('extension/engine/manifest.json')
        engine=json.loads(b)
        if pin!={'digest':sha256(b).hexdigest(),'version':version} or engine['version']!=version:
            raise ValueError('엔진 지문 또는 버전')
        if set(engine['files'])!=set(json.loads((root/'tools/engine-files.json').read_bytes())):
            raise ValueError('내장 엔진 허용 목록')
        permitted={'extension/LICENSE.txt','extension/dist/portfolio.json','extension.vsixmanifest','[Content_Types].xml','extension/package.json','extension/readme.md',
            'extension/dist/builtin.json','extension/engine/manifest.json','extension/media/agent.svg','extension/media/chat.css',
            'extension/media/icon.png','extension/changelog.md','extension/SUPPORT.md','extension/THIRD_PARTY_NOTICES.md'}
        permitted.update('extension/dist/'+p+'.js' for p in
            'buffer chat core distribution extension history install profiles tour transfer view'.split())
        for k,h in engine['files'].items():
            if not (k=='qagent' or re.fullmatch(r'agent/(?:[A-Za-z0-9_]+/)*[A-Za-z0-9_]+\.py',k)):raise ValueError(k)
            key='extension/engine/'+k
            if sha256(z.read(key)).hexdigest()!=h:raise ValueError(k)
            permitted.add(key)
        if permitted!=set(z.namelist()):raise ValueError('VSIX 허용 목록 차이 '+str(permitted^set(z.namelist())))
        return {k:sha256(z.read(k)).hexdigest() for k in sorted(permitted)}


if __name__=='__main__':
    path=ROOT/'vscode'/filename(validate())
    print('PASS',path.name,len(inspect(path)))
    path.with_suffix('.vsix.sha256').write_text(sha256(path.read_bytes()).hexdigest()+'  '+path.name+'\n')
