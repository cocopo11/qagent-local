"""Install a pinned Linux runtime under the extension's private data directory."""
import hashlib
import http.client
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import tarfile
import tempfile
from urllib.parse import urlsplit

from agent.execution import require_execution

ARCHIVE = 'llama-b13435-bin-ubuntu-cuda-12.8-x64.tar.gz'
URL = 'https://github.com/ggml-org/llama.cpp/releases/download/b13435/' + ARCHIVE
SHA = '1d675766960981da835b23a5ef0031a2d86992b3782572a0123f34157f18ac52'
RESERVE = 1024**3
SOURCE = 'ggml-org/llama.cpp'
# The release's archive digest is the trust anchor. Check the extracted payload
# against the previously tested build too. Never execute a file to inspect it.
PAYLOAD = {
    'llama-server':'c08015d38477f5882eae83a6e7448c3e932d262f1e654396176601efb2100b9a',
    'libllama-server-impl.so':'174bb9189d2ac92fb91df5340428f439558cb117d07fc8161e4aaa347469a601',
    'libllama.so.1':'f159a5cc9c1da0412c451511d4ad3d37d1f812de72132595ac4d6229aa9f8f2c',
    'libllama-common.so.1':'fc105d4ebb79818b6cf3c90aa566dbb27cc947e1749e607389a481ab2cf133aa',
    'libggml-base.so.1':'fab0b4e68eed2d836e17b62e63597a4c4f9ea887aaefb0002bab8c427dacd5fe',
    'libggml.so.1':'9793733fafb658222f073e551128f2f5b5862070f063fcb401f4c2e5421cf108',
    'libggml-cuda.so':'68506b6ce3abb1e22eb6e406b44cde21b0de5c1efc2b71ce421da3c37e3f6fe3',
    'libggml-cpu-x64.so':'5b8d918b2dabd9b6f44713145d22dfacc64db5207ae48574442d012e193bba88',
    'libmtmd.so.1':'9fe9bcb3d9b054c6759f6d4c65d183c0fb0803e97f4e2bffc6fb3249b45f3ae4',
    'LICENSE':'94f29bbed6a22c35b992c5c6ebf0e7c92f13b836b90f36f461c9cf2f0f1d010d',
}
SYSTEM = ('libcuda.so.1','libcudart.so.12','libcublas.so.12','libcublasLt.so.12',
          'libssl.so.3','libcrypto.so.3','libgomp.so.1','libstdc++.so.6')
LIBDIRS = ('/usr/local/cuda-12.8/lib64','/usr/lib/wsl/lib','/usr/lib/x86_64-linux-gnu','/lib/x86_64-linux-gnu')


def verified(folder, check):
    if folder.resolve() != folder or not folder.is_dir() or folder.stat().st_mode & 0o077:
        return False
    if {p.name for p in folder.iterdir()} != set(PAYLOAD):
        return False
    for name, digest in PAYLOAD.items():
        check()
        path = folder/name
        if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
            return False
        with path.open('rb') as f:
            if hashlib.file_digest(f, 'sha256').hexdigest() != digest:
                return False
    return os.access(folder/'llama-server', os.X_OK)


def environment(base, root, resources, check):
    require_execution()
    release = platform.freedesktop_os_release()
    supported = (platform.system() == 'Linux' and platform.machine() == 'x86_64'
                 and release.get('ID') == 'ubuntu' and release.get('VERSION_ID') == '24.04')
    missing = [name for name in SYSTEM if not any((Path(d)/name).is_file() for d in LIBDIRS)]
    folder = base/'.qagent-runtime'/'b13435'
    binary = None
    if verified(folder, check):
        binary = dict(path=str(folder/'llama-server'),source=SOURCE,version='b13435',sha256=PAYLOAD['llama-server'])
    existing = []
    for directory in (Path.home()/'.local/bin',Path('/usr/local/bin'),Path('/usr/bin')):
        candidate = directory/'llama-server'
        if candidate.is_file() and not candidate.resolve().is_relative_to(root):
            existing.append(str(candidate))
    driver = resources.get('driver','').split('.')[0]
    compatible = (supported and not missing and 'RTX 5090' in (resources['gpu'] or '')
                  and driver.isdigit() and int(driver)>=570)
    return dict(os=release.get('PRETTY_NAME','Linux'),wsl='microsoft' in platform.release().lower(),
                arch=platform.machine(),supported=supported,missing=missing,compatible=compatible,
                binary=binary,existing=existing,free=shutil.disk_usage(base).free,required=RESERVE,
                url=URL,sha256=SHA,damaged=not binary and folder.exists())


def fetch():
    require_execution()
    target = URL
    for _ in range(3):
        url = urlsplit(target)
        if url.scheme!='https' or url.netloc not in ('github.com','release-assets.githubusercontent.com'):
            raise ValueError('공식 GitHub 배포 경로가 아닙니다.')
        conn = http.client.HTTPSConnection(url.hostname, timeout=30)
        try:
            conn.request('GET',url.path+('?'+url.query if url.query else ''),headers={'Accept-Encoding':'identity'})
            response = conn.getresponse()
            if response.status in (301,302,303,307,308):
                target = response.getheader('Location','')
                continue
            size = int(response.getheader('Content-Length','0'))
            if response.status!=200 or not 0<size<=RESERVE//2:
                raise ValueError('실행 환경 배포본 크기 또는 응답 오류')
            while block := response.read(1024**2):
                yield size, block
            return
        except (OSError,http.client.HTTPException):
            raise ValueError('GitHub 수신 중단 · 연결을 확인하고 실행 환경 설치를 다시 선택하세요.') from None
        finally:
            conn.close()
    raise ValueError('배포 경로 변경 한도 초과')


def unpack(archive, dest, check):
    # Only copy known regular file contents. Ignore tar links, ownership and permissions.
    remaining = {v:k for k,v in PAYLOAD.items()}
    expanded = 0
    with tarfile.open(archive, 'r|gz') as tar:
        for i, member in enumerate(tar):
            check()
            path = PurePosixPath(member.name)
            expanded += member.size
            if i>=256 or path.is_absolute() or '..' in path.parts or expanded>RESERVE//2:
                raise ValueError('실행 환경 압축 목록 또는 크기 오류')
            if not member.isfile() or not (path.name in PAYLOAD or path.name.startswith('lib')):
                continue
            with tar.extractfile(member) as stream, tempfile.TemporaryFile(dir=dest) as tmp:
                shutil.copyfileobj(stream,tmp,1024**2)
                tmp.seek(0)
                name = remaining.pop(hashlib.file_digest(tmp,'sha256').hexdigest(),None)
                if not name:
                    continue
                tmp.seek(0)
                with (dest/name).open('xb') as f:
                    shutil.copyfileobj(tmp,f,1024**2)
                (dest/name).chmod(0o700 if name=='llama-server' else 0o600)
    if remaining or not verified(dest,check):
        raise ValueError('실행 파일 또는 공유 라이브러리 검증 실패 · 수동 설치를 확인하세요.')


def stage(home, blocks, task):
    """Called after native confirmation. Injection of bytes is for offline tests."""
    final = home/'b13435'
    if final.is_symlink():
        raise ValueError('실행 환경 경로 링크 차단')
    if verified(final,task.check):
        return
    if shutil.disk_usage(home).free < RESERVE:
        raise ValueError('실행 환경 설치에 1 GiB 여유 공간이 필요합니다.')
    from agent.pinned import transfer_progress
    progress = transfer_progress(task,'llama.cpp')
    with tempfile.TemporaryDirectory(dir=home) as tmp:
        archive = Path(tmp)/'archive'
        dest = Path(tmp)/'runtime'
        dest.mkdir(mode=0o700)
        size = done = 0
        state = hashlib.sha256()
        with archive.open('xb') as f:
            for total, block in blocks:
                task.check()
                size = size or total
                if total!=size or not block or not done+len(block)<=size<=RESERVE//2:
                    raise ValueError('배포본 수신 범위 오류')
                f.write(block)
                state.update(block)
                done += len(block)
                progress(done,size)
        if done!=size or state.hexdigest()!=SHA:
            raise ValueError('공식 실행 환경 SHA-256 불일치 · 설치 중지')
        task.progress('llama.cpp · 실행 파일과 공유 라이브러리 확인 중')
        unpack(archive,dest,task.check)
        task.check()
        old = None
        if final.exists():
            old = Path(tempfile.mkdtemp(prefix='.rejected-',dir=home))/'previous'
            final.rename(old)
        try:
            dest.rename(final)
        except OSError:
            if old:
                old.rename(final)
            raise


def manage(base, root, action, task):
    from agent.managed import hardware,lock_file
    from agent.model_store import location
    require_execution()
    resources=hardware()
    info=environment(base,root,resources,task.check)
    if action=='runtimeStatus':
        return info
    if action!='runtimeInstall' or not info['compatible']:
        raise ValueError('자동 설치 조건 미충족 · Ubuntu 24.04 x64, RTX 5090, 드라이버와 CUDA 12.8 라이브러리를 확인하세요.')
    if not info['binary']:
        home=location(base,'.qagent-runtime')
        if home.stat().st_mode&0o077:
            raise ValueError('전용 실행 환경 폴더 권한을 확인하세요.')
        fd=lock_file(home/'.lock')
        try:
            task.progress('llama.cpp · 공식 배포본 수신 준비')
            stage(home,fetch(),task)
        finally:
            os.close(fd)
    return environment(base,root,resources,task.check)
