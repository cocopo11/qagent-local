import type {ChildProcessWithoutNullStreams} from 'node:child_process';
import type {Row} from './winHost';
import {gpuNotice} from './winGpu';

// Strictly sequential. Cancellation drops the pipe, the coordinator and its Windows job.
export class ModelPipe {
    private pending?:{accept:(r:Row)=>void,fail:(e:Error)=>void,timer:NodeJS.Timeout};
    private closed=false;
    private input='';
    constructor(private child:ChildProcessWithoutNullStreams,private guard:()=>void,private stopped:()=>void,private diagnostic=false){
        child.stderr.resume();
        child.stdout.setEncoding('utf8');
        child.stdout.on('data',(chunk:string)=>{
            this.input+=chunk;
            if(!this.pending||this.input.length>320000)return this.close();
            if(!this.input.includes('\n'))return;
            try{
                this.guard();
                const row=JSON.parse(this.input);
                if(row?.gpuBlock)return this.close(gpuNotice(row.gpuBlock,false));
                if(!row||typeof row!=='object'||row.error)return this.close(this.diagnostic?
                    'GPU 진단에 실패했습니다. 다른 세션과 실행 권한을 확인하세요.':row?.error);
                const {timer,accept}=this.pending;
                this.pending=undefined;
                this.input='';
                clearTimeout(timer);
                accept(row);
            }catch{this.close();}
        });
        for(const stream of [child,child.stdin,child.stdout]){
            stream.once('error',()=>this.close());
        }
        child.once('close',()=>this.close());
    }
    async request(data:unknown,timeout=210000):Promise<Row>{
        this.guard();
        if(this.closed||this.pending)throw Error('모델 연결을 확인하세요.');
        const line=JSON.stringify(data)+'\n';
        if(Buffer.byteLength(line)>131072)throw Error('요청이 너무 큽니다.');
        return new Promise((accept,fail)=>{
            const timer=setTimeout(()=>this.close(this.diagnostic?'시간 초과로 GPU 진단을 중단했습니다.':'응답 시간 초과로 모델을 종료했습니다.'),timeout);
            this.pending={accept,fail,timer};
            this.child.stdin.write(line);
        });
    }
    close(reason='모델 세션이 종료됐습니다.'){
        if(this.closed)return;
        this.closed=true;
        if(this.pending){
            clearTimeout(this.pending.timer);
            this.pending.fail(Error(reason));
            this.pending=undefined;
        }
        if(this.child.exitCode===null && !this.child.killed)this.child.kill();
        this.input='';
        this.stopped();
    }
}

export function sameDocument(body:string,expected:string,version:number,prior:number,dirty:boolean){
    if(dirty||version!==prior||body!==expected)
        throw Error('저장된 원문 또는 버전이 바뀌었습니다. 새 제안을 요청하세요.');
}
export function checkResult(r:Row){
    if(!Array.isArray(r.before)||!Array.isArray(r.after)||!r.after.length||r.after.length>20||
       r.before.length!==r.after.length||[...r.before,...r.after].some(v=>typeof v?.ok!=='boolean')||
       r.passed!==r.after.every((v:Row)=>v.ok))throw Error('불완전한 검사 결과입니다.');
    return r.after.map((v:Row,i:number)=>{
        const show=(x:Row)=>x.error?'계산 불가':(x.ok?'일치':'불일치')+
            ('value' in x?' '+JSON.stringify(x.value):'');
        return (i+1)+'. '+show(r.before[i])+' → '+show(v);
    }).join('\n');
}

export function projectSummary(row:Row){
    const keys=['pass','fail','error','skip'];
    if(!Number.isSafeInteger(row.total)||row.total<1||!/^[a-f0-9]{64}$/.test(row.testDigest)||
       !Array.isArray(row.failed)||row.failed.some((x:unknown)=>typeof x!=='string')||
       [row.before,row.after].some(side=>!side||keys.some(k=>!Number.isSafeInteger(side[k])||side[k]<0)||
          keys.reduce((s,k)=>s+side[k],0)!==row.total)||
       row.passed!==(row.after.pass===row.total)||row.failed.length!==Math.min(row.total-row.after.pass,8))
        throw Error('프로젝트 검사 결과가 불완전합니다.');
    const format=(counts:Row)=>'통과 '+counts.pass+' · 실패 '+counts.fail+' · 오류 '+counts.error+' · 생략 '+counts.skip;
    return '원본   '+format(row.before)+'\n변경   '+format(row.after)+
        (row.failed.length?'\n확인할 테스트 (최대 8건)\n'+row.failed.join('\n'):'');
}
