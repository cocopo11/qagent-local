"""제품 CLI. 실제 모델 동작은 명시적 실행 정책과 전송 동의를 모두 통과한다."""
import argparse
import getpass
import hashlib
import json
from agent.edit_contract import parse as strict_json
from pathlib import Path
import secrets
import re
from agent.gguf import parts,verify
import subprocess
import sys

from agent.execution import require_execution
from agent.providers import CATALOG,Profile,Provider
from agent.ide.service import Service
from agent.ide.stdio import Task


RESEARCH=("llama","qlora-a","qlora-b")


def inspect(config):
    p=Profile.parse(config['profile'])
    if p.name not in ('cpu','gpu') or p.endpoint!='http://127.0.0.1:8080/v1/chat/completions':
        raise ValueError('관리 서버는 127.0.0.1:8080 전용')
    for k in ('binary','gguf')+(('adapter',) if 'adapter' in config else ()):
        item=config[k]
        f=Path(item['path'])
        if not f.is_absolute() or not f.is_file() or (k!="gguf" and f.resolve()!=f) or not item['source'] or not item['version']:
            raise ValueError('리소스 출처·경로·버전 확인')
        if not isinstance(item.get('sha256'),str) or not re.fullmatch('[0-9a-f]{64}',item['sha256']):
            raise ValueError('리소스 SHA-256 필요')
    parts(config['gguf'])
    if 'adapter' in config and len(parts(config['adapter']))!=1:
        raise ValueError('단일 GGUF 어댑터만 지원')
    return p


def arguments(config,check=lambda:None):
    require_execution()
    p=inspect(config)
    def asset(k):
        item=config[k]
        f=Path(item['path'])
        if k!='binary':
            verify(parts(item),check)
            return str(f)
        with f.open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest()!=item['sha256']:
                raise ValueError('리소스 무결성 오류')
        return str(f)
    args=[asset('binary'),'--host','127.0.0.1','--port','8080','--no-webui','--alias',p.model,
          '-m',asset('gguf'),'-c',str(p.length),'-ngl',str(p.offload),'-t','2']
    if p.name=='cpu':
        args+=['--device','none']
    if 'adapter' in config:
        args+=['--lora',asset('adapter')]
    return args


def launch(config):
    args=arguments(config)
    return subprocess.run(args,check=True).returncode


class Console(Task):
    def transfer(self,p,body,simulated):
        require_execution()
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise ValueError('대화형 터미널 필요')
        print(p.endpoint,p.model,hashlib.sha256(body).hexdigest())
        print(body.decode().replace('\x1b',''))
        if input('위 본문 한 건 전송에 동의하면 전송 입력 > ')!='전송':
            raise InterruptedError
        return getpass.getpass('이번 요청의 인증 값 (불필요하면 Enter) > ')


def main(argv):
    a=argparse.ArgumentParser()
    a.add_argument('op',choices=['list','inspect','serve','model','ask','why','review','plan','propose','search','callers','test','fix','diff','diagnose'])
    a.add_argument('-p',default='.')
    a.add_argument('--profile',default='offline',choices=CATALOG)
    a.add_argument('--config',type=Path)
    a.add_argument('--batch',action='store_true',help='stdin JSON Lines · 비모델 또는 모의 전용')
    a.add_argument('--params',default='{}')
    args=a.parse_args(argv)
    if args.op=='list':
        print(json.dumps(dict(product={k:v for k,v in CATALOG.items() if k not in RESEARCH and k not in ('mock','fixture')},
                              research_only={k:CATALOG[k] for k in RESEARCH},simulation=['mock','fixture'])))
        return 0
    try:
        if args.op=='inspect':
            config=strict_json(args.config.read_text())
            p=inspect(config)
            files=parts(config['gguf'])
            print(len(files),'GGUF ·',sum(Path(x['path']).stat().st_size for x in files),'bytes')
            print(p.name,p.device,'경로 확인 · 무결성 및 장치 미검증')
            return 0
        if args.op=='serve':
            require_execution()
            if not args.config or not sys.stdin.isatty() or input('검증된 실행 파일을 직접 시작하면 시작 입력 > ')!='시작':
                return 1
            return launch(strict_json(args.config.read_text()))
        data=strict_json(args.config.read_text()) if args.config else {'name':args.profile}
        s=Service(str(Path(args.p).absolute()))
        s.models=Provider(s.root,data.get('profile',data))
        task=Console(dict(project=s.project,session=secrets.token_hex(16),request=secrets.token_hex(16)),lambda e:None)
        try:
            s.handle('open',{},task)
            if args.batch and s.models.spec.name not in ('mock','fixture','offline'):
                raise ValueError('일괄 요청은 오프라인 전용')
            commands=(strict_json(line) for line in sys.stdin) if args.batch else [dict(op=args.op,params=strict_json(args.params))]
            for command in commands:
                if command['op'] not in ('ask','why','review','plan','propose','search','callers','test','fix','diff','diagnose','model'):
                    raise ValueError('지원하지 않는 작업')
                task.ids['request']=secrets.token_hex(16)
                result=s.handle(command['op'],command['params'],task)
                if result.get('proposal'):
                    v=result['proposal']
                    result['diffs']=[s.handle('diff',dict(id=v['id'],version=v['version'],path=f['path']),task)
                                     for f in v['files']]
                print(json.dumps(result,ensure_ascii=False),flush=True)
        finally:
            s.close()
        return 0
    except (ValueError,KeyError,TypeError,RuntimeError,OSError,KeyboardInterrupt,subprocess.SubprocessError) as exc:
        print(str(exc) if isinstance(exc,(RuntimeError,ValueError)) else '설정 확인 또는 요청 취소',file=sys.stderr)
        return 1
