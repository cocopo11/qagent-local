import {mkdir,mkdtemp,rm,writeFile} from 'node:fs/promises';
import {posix} from 'node:path';
import {Bridge,Row} from './core';
import {installation} from './install';

const files=['balance.py','batch.py','ledger.py','접수.py','test_batch.py'];
export const lessons=['sampleOpen','sampleCalls','sampleChange'];

// The project and the index are disposable. Never run examples or pass workspace paths.
export async function lesson(engine:string,step:string){
    if(!lessons.includes(step))throw Error('예제 단계를 확인하세요.');
    await installation(engine,true);
    const bodies:Record<string,string>={...require('./portfolio.json')};
    const tmp=await mkdtemp('/tmp/qagent-tour-');
    const root=posix.join(tmp,'portfolio');
    let bridge:Bridge|undefined;
    try{
        await mkdir(root,{mode:0o700});
        const changed=step==='sampleChange';
        const original=bodies['ledger.py'];
        if(changed)bodies['ledger.py']=original.replace('return False','return True');
        for(const file of files)await writeFile(posix.join(root,file),bodies[file],{flag:'wx',mode:0o600});
        const client=bridge=new Bridge(engine,root,()=>{},true,false,tmp);
        const call=(op:string,p:Row={})=>client.call(op,p).promise;
        await call('open');
        const model=await call('model');
        if(model.provider!=='offline'||model.execution_allowed)throw Error('오프라인 예제 연결을 확인하세요.');
        const first=step==='sampleOpen';
        const path=first?'balance.py':'batch.py';
        const text=first?'sumpos([2,-1,3])의 계산 과정을 보여 주세요':'count(["a", None, "a", "b"])의 결과와 호출 순서를 보여 주세요';
        const result=await call('why',{path,cursor:first?1:3,text});
        const items:Row[]=result.items.filter((i:Row)=>['입력 추적','호출 흐름','누적 규칙','변경 영향'].includes(i.topic));
        const links:Row[]=result.links.filter((i:Row)=>files.includes(i.path));
        return {path,step,text,items,links,original,bodies,calculated:result.calculated};
    }finally{
        bridge?.dispose();
        await rm(tmp,{recursive:true,force:true,maxRetries:3});
    }
}

export function hostGuide(platform:string,remote?:string){
    return platform!=='linux'||(remote&&remote!=='wsl')?
        'Linux x64 창이 필요합니다. Windows라면 WSL과 Ubuntu를 준비하고 VS Code WSL 확장에서 새 WSL 창을 여세요.':'';
}
