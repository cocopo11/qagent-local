import {spawn} from 'node:child_process';
import {createInterface} from 'node:readline';
import {posix} from 'node:path';
import {realpath,stat} from 'node:fs/promises';
import {Row,executionEnv} from './core';
import {installation} from './install';

export const samples=['draft','review'];
export type Preference={key:string, folder?:string};
export function preferences(raw?:Row):Preference{
    return {key:raw&&samples.includes(raw.key)?raw.key:'draft',
        folder:typeof raw?.folder==='string'&&raw.folder.startsWith('/')?raw.folder:undefined};
}
export async function validateFolder(folder:string,roots:string[]){
    if(!posix.isAbsolute(folder)||posix.normalize(folder)!==folder||folder==='/'||/[\x00-\x1f]/.test(folder)||
        roots.some(r=>folder===r||folder.startsWith(r+'/')||r.startsWith(folder+'/.qagent-samples-19/'))||
        await realpath(folder)!==folder||!(await stat(folder)).isDirectory())
        throw Error('프로젝트와 엔진 밖에 있는 개인 폴더를 선택하세요. 링크는 사용할 수 없습니다.');
}

// 자식은 오직 무결성 검증된 내장 수신기다. 웹뷰가 임의 경로나 실행 명령을 넘길 수 없다.
export class Transfer {
    private stop?:(s:string)=>void;
    private active=false;
    get busy(){return this.active;}
    interrupt(cancel=false){this.stop?.(cancel?'cancel':'pause');}
    async run(engine:string,folder:string,key:string,action:string,post:(row:Row)=>void):Promise<Row>{
        if(this.active)throw Error('진행 중인 작업을 먼저 마치세요.');
        if(!samples.includes(key)||!['status','install','resume','retry','verify','remove','cancel'].includes(action))
            throw Error('알 수 없는 합성 파일 작업입니다.');
        this.active=true;
        let pending='';
        this.stop=s=>{pending=s;};
        try{
            const info=await installation(engine,true);
            if(pending)throw Error('시작 전에 중단했습니다. 상태를 다시 확인하세요.');
            return await new Promise<Row>((resolve,reject)=>{
                const child=spawn('/usr/bin/python3',['-I','-B','-S',posix.join(info.engine,'agent/model_store.py'),folder,key,action],{
                    cwd:info.engine,env:{LANG:'C.UTF-8',PATH:'/usr/bin:/bin',HF_HUB_OFFLINE:'1',TRANSFORMERS_OFFLINE:'1',
                        ...executionEnv({QAGENT_CPU_ONLY:'1'})},stdio:['pipe','pipe','ignore']});
                let result:Row|undefined;
                child.stdin.on('error',()=>{ /* 종료와 중단이 겹칠 때 close에서 상태 확인 */ });
                this.stop=s=>{if(child.stdin.writable)child.stdin.end(s+'\n');};
                createInterface({input:child.stdout}).on('line',line=>{
                    try{
                        const row=JSON.parse(line);
                        if(row.event==='progress')post(row);
                        else if(row.event==='inventory'||row.event==='error')result=row;
                    }catch{this.interrupt();}
                });
                child.once('error',()=>reject(Error('Python 실행 실패 · 설치 상태를 확인하세요.')));
                child.once('close',code=>{
                    if(code!==0||!result)reject(Error('수신기가 중단됐습니다. 새로 고친 뒤 재개하세요.'));
                    else if(result.event==='error')reject(Error(result.message));
                    else resolve(result);
                });
            });
        }finally{this.stop=undefined;this.active=false;}
    }
}
