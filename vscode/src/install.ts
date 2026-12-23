import {access,lstat,realpath,readdir,readFile} from 'node:fs/promises';
import {constants} from 'node:fs';
import {posix} from 'node:path';
import {toWSL,hash} from './core';

// 폴더 하나만 점검한다. 사용자 선택 전에 프로젝트 안의 실행 경로를 찾지 않는다.
export async function installation(value:string,builtin=false) {
    const engine=toWSL(value).replace(/\/+$/,'');
    if(!engine||!posix.isAbsolute(engine)||posix.normalize(engine)!==engine||/[\x00-\x1f]/.test(engine))
        throw Error('신뢰하는 QAgent 0.21 엔진 폴더를 선택하세요.');
    if(await realpath(engine).catch(()=>'')!==engine)
        throw Error('실제 엔진 폴더를 찾지 못했습니다. WSL 절대 경로를 확인하세요.');
    for(const file of ['qagent','agent/version.py','agent/execution.py','agent/providers.py','agent/evidence13.py','agent/why.py','agent/why_rules.py','agent/why_sequence.py','agent/ide/stdio.py','agent/ide/editor.py','agent/ide/service.py']){
        const path=posix.join(engine,file);
        if(await realpath(path).catch(()=>'')!==path||!(await lstat(path)).isFile())
            throw Error('0.21 엔진 구성 누락 또는 링크 · '+file);
    }
    const version=(await readFile(posix.join(engine,'agent/version.py'),'utf8').catch(()=>''));
    if(!version.split('\n').includes('VERSION = "'+require('./builtin.json').version+'"'))throw Error('엔진 '+require('./builtin.json').version+' 필요 · 내장 엔진으로 재설정하세요.');
    if(builtin){
        const pin=require('./builtin.json');
        if(await realpath(posix.join(engine,'manifest.json'))!==posix.join(engine,'manifest.json'))throw Error('설치 목록 링크 차단');
        const manifest=await readFile(posix.join(engine,'manifest.json'));
        if(hash(manifest)!==pin.digest)throw Error('설치 목록 손상 · VSIX 재설치 필요');
        const data=JSON.parse(manifest.toString());
        if(data.version!==pin.version)throw Error('내장 엔진 버전 불일치');
        const expected=new Map<string,string>(Object.entries(data.files));
        expected.set('manifest.json',pin.digest);
        async function verify(folder:string){
            for(const item of await readdir(folder,{withFileTypes:true})){
                const path=posix.join(folder,item.name),key=posix.relative(engine,path);
                if(item.isDirectory()){await verify(path);continue;}
                if(!item.isFile()||!expected.has(key)||(await lstat(path)).size>2*1024*1024||
                    hash(await readFile(path))!==expected.get(key))throw Error('내장 엔진 무결성 오류 · VSIX 재설치 필요');
                expected.delete(key);
            }
        }
        await verify(engine);
        if(expected.size)throw Error('내장 엔진 누락 · VSIX 재설치 필요');
        const python=await realpath('/usr/bin/python3').catch(()=>'');
        if(!supported(python))throw Error('시스템 Python 3.12 또는 3.13 필요');
        await access(python,constants.X_OK);
        return {engine,python,venv:false,builtin:true};
    }
    const venv=posix.join(engine,'.venv/bin/python');
    const python=await realpath(venv).catch(()=>'');
    if(python){
        if(!/^\/usr\/bin\/python3\.\d+$/.test(python)&&!python.startsWith(engine+'/.venv/bin/'))
            throw Error('신뢰할 수 있는 WSL Python 가상환경 경로를 확인하세요.');
        await access(venv,constants.X_OK);
    }else{
        try{await lstat(venv);throw Error('가상환경의 Python 링크가 끊어졌습니다.');}
        catch(err){if((err as NodeJS.ErrnoException).code!=='ENOENT')throw err;}
        await access('/usr/bin/python3',constants.X_OK);
    }
    return {engine,python:python||'/usr/bin/python3',venv:!!python,builtin:false};
}

export function supported(path:string){return /^\/usr\/bin\/python3\.(12|13)$/.test(path);}
