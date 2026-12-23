"""프로젝트별 사용자 전용 보관소. 저널과 백업을 별도로 인증 암호화한다."""
from contextlib import contextmanager
import ctypes as C
import json
import os
import re
from .files import walk,directory,read,create,filesystem,rename,digest


def encode(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()


def fingerprint(data):
    return digest(encode(data))


class Vault:
    def __init__(self,fd,project):
        self.fd=fd
        self.project=project
        self.lib=C.CDLL('/lib/x86_64-linux-gnu/libsodium.so.23')
        if self.lib.sodium_init()<0:
            raise ValueError('로컬 백업 암호화 초기화 실패')
        self.key=self.raw('key')
        if self.key is None:
            if self.ids():
                raise ValueError('복구 키 누락')
            self.key=os.urandom(32)
            create(fd,'key',self.key)
        if len(self.key)!=32:
            raise ValueError('복구 키 오류')

    def ids(self):
        return sorted([p for p in os.listdir(self.fd) if re.fullmatch(r'A[0-9]+',p)],key=lambda p:int(p[1:]))

    def raw(self,name):
        return read(self.fd,name,100*1024*1024,True)[1]

    def save(self,name,obj,new=False):
        message=encode([self.project,name,obj])
        nonce=os.urandom(24)
        out=C.create_string_buffer(len(message)+16)
        if self.lib.crypto_secretbox_easy(out,message,C.c_ulonglong(len(message)),nonce,self.key):
            raise ValueError('로컬 암호화 실패')
        if new:
            create(self.fd,name,nonce+out.raw)
            return
        temp='.log-'+os.urandom(16).hex()
        create(self.fd,temp,nonce+out.raw)
        rename(self.fd,temp,name,0)
        os.fsync(self.fd)

    def load(self,name):
        if not re.fullmatch(r'A[0-9]+(?:\.backup)?',name):
            raise ValueError('작업 ID 형식 오류')
        data=self.raw(name)
        if not data or len(data)<40:
            raise ValueError('작업 또는 복구 자료 없음')
        message=C.create_string_buffer(len(data)-40)
        if self.lib.crypto_secretbox_open_easy(message,data[24:],C.c_ulonglong(len(data)-24),data[:24],self.key):
            raise ValueError(name.split('.')[0]+' 복구 자료 인증 실패 · 적용 중지, 보관소의 신뢰할 수 있는 사본 확인 필요')
        project,key,value=json.loads(message.raw)
        if project!=self.project or key!=name:
            raise ValueError('복구 자료 출처 불일치')
        return value

    def pending(self):
        return [k for k in self.ids() if self.load(k)['state'] not in ('완료','복구 완료','수동 종결')]


@contextmanager
def vault(repo):
    folder=repo.path.parent
    if folder.resolve().is_relative_to(repo.root):
        raise ValueError('보관소는 프로젝트 외부에 필요합니다.')
    with walk(folder) as d:
        directory(d,True)
        if filesystem(d)!=0xef53:
            raise ValueError('비공개 ext4 보관소 필요')
        try:
            os.mkdir('operations',0o700,dir_fd=d)
            os.fsync(d)
        except FileExistsError:
            pass
        with walk(folder/'operations') as fd:
            directory(fd,True)
            yield Vault(fd,repo.id)
