import {createHash, randomBytes} from 'node:crypto';
import {posix} from 'node:path';
import {spawn, ChildProcess} from 'node:child_process';
import {createInterface} from 'node:readline';
import {Writable} from 'node:stream';

export const id = () => randomBytes(16).toString('hex');
export const hash = (s:string|Buffer) => createHash('sha256').update(s).digest('hex');
export const actions = ['whyProposal','buffer','diff','previous','check','test','fix','regenerate','apply','patch','reject'];
export const modes = ['why','ask','search','callers','review','plan','edit','generate','testgen','refactor'];
export const globals = ['sampleOpen','sampleCalls','sampleChange','runtime','connectionTest','openFolder','localSetup','hardware','catalog','verifyModel','provider','assets','introDone','resetSetup','offline','owned','endpoint','api','help','builtin','why','whyGit','provider','revoke','engine','doctor','newChat','history','settings','context','model','switch','reconnect','undo','recover','index','gitReview','cancel','test','explain'];
export function safePath(s:unknown):s is string {
    return typeof s==='string' && s.length>0 && s.length<4096 &&
        !/[\\:\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/u.test(s) &&
        !s.split('/').some(x=>!x||x==='.'||x==='..');
}
export function relative(root:string, file:string) {
    const s=posix.relative(root,file);
    return safePath(s) && posix.join(root,s)===file ? s : undefined;
}
export function patchDestination(root:string, file:string) {
    if(!posix.isAbsolute(file)||posix.normalize(file)!==file||!file.endsWith('.patch')||
       !safePath(file.slice(1)))return false;
    const fold=(p:string)=>p.normalize('NFC').toLowerCase();
    const target=fold(file),project=fold(root);
    return target!==project && !target.startsWith(project+'/');
}
export function toWSL(s:string) {
    return /^[a-zA-Z]:[\\/]/.test(s)?'/mnt/'+s[0].toLowerCase()+'/'+s.slice(3).replace(/\\/g,'/'):s;
}
export type Row=Record<string,any>;
export type Proposal={id:string,version:number,label:string,files:Array<{path:string,before:string|null,added:number,deleted:number,reasons:string[]}>,rejected:boolean};
export type Version={version:number,dirty:boolean,body:string,uri:string,instance:string,eol:string};
export type Snapshot=Map<string,Version>;
export function same(before:Snapshot, after:Snapshot, paths:string[]) {
    for (const p of paths) {
        const a=before.get(p), b=after.get(p);
        if (a?.dirty || b?.dirty || a?.version!==b?.version || a?.body!==b?.body || a?.uri!==b?.uri || a?.instance!==b?.instance || a?.eol!==b?.eol)
            throw Error('문서가 변경되었거나 미저장 상태입니다. 다시 검토하세요 · '+p);
    }
}
export function allowed(data:Row) {
    if (!data || typeof data!=='object' || Array.isArray(data)) return false;
    switch (data.type) {
        case 'asset':return Object.keys(data).length===3 && ['draft','review'].includes(data.key) &&
            ['status','install','remove','pause','resume','cancel','verify','retry','choose','folder','default'].includes(data.action);
        case 'ready': return true;
        case 'command': return globals.includes(data.name);
        case 'submit': return modes.includes(data.mode) && typeof data.text==='string' && !!data.text.trim() && data.text.length<=10000;
        case 'remove': return safePath(data.path);
        case 'action': return actions.includes(data.name) && /^P\d+ v[1-9]\d*$/.test(data.label) &&
            (data.path===undefined || safePath(data.path));
        case 'diagnose': return typeof data.run==='string' && /^R[0-9]+$/.test(data.run);
        case 'follow': return ['easy','alternatives','impact','cost','calls','tests','quiz','level','question','detail','next','previous'].includes(data.name)
            && typeof data.ref==='string' && /^[0-9a-f]{32}$/.test(data.ref);
        case 'whyReview': case 'location': case 'resolve': return typeof data.ref==='string' && /^[0-9a-f]{32}$/.test(data.ref);
        default:return false;
    }
}
export type Event = {event:string,session:string,project:string,request:string} & Row;
type Pending = {op:string,resolve:(r:Row)=>void,reject:(e:Error)=>void,onEvent:(event:Event)=>void};
export class Bridge {
    readonly session=id();
    readonly project:string;
    private child:ChildProcess;
    private pending=new Map<string,Pending>();
    private closed=false;
    private cancelling=new Set<string>();
    constructor(readonly engine:string, readonly root:string, onError:(s:string)=>void,builtin=false,permission?:boolean,tourHome?:string) {
        this.project=hash(root);
        this.child=spawn('/bin/bash',[posix.join(engine,'qagent'),'stdio','--project',root,'--session',this.session,'--host'],
            {cwd:engine,stdio:['pipe','pipe','pipe','pipe'],env:{
                HOME:tourHome||process.env.HOME, PATH:'/usr/local/bin:/usr/bin:/bin:/usr/lib/wsl/lib',
                LANG:'C.UTF-8',QAGENT_HOME:builtin?undefined:process.env.QAGENT_HOME,HF_HUB_OFFLINE:'1',TRANSFORMERS_OFFLINE:'1',
                ...executionEnv(process.env,permission),
                ...(tourHome?{QAGENT_CPU_ONLY:'1',QAGENT_ALLOW_MODEL_EXECUTION:'0',QAGENT_DISABLE_MODEL_EXECUTION:'1',QAGENT_DEV_FIXTURE:'0'}:{}),UNSLOTH_DISABLE_STATISTICS:'1',HF_HUB_DISABLE_TELEMETRY:'1'
            }});
        const lost=()=>{
            if(this.closed)return;
            this.closed=true;
            const text='QAgent 연결 종료 · 설치 경로, Python과 프로젝트 루트를 확인한 뒤 다시 연결하세요.';
            this.rejectAll(text);
            onError(text);
        };
        this.child.once('error',lost);
        this.child.once('close',lost);
        this.child.stdin!.on('error',lost);
        this.child.stdio[3]!.on('error',lost);
        this.child.stderr!.resume();
        createInterface({input:this.child.stdout!,crlfDelay:Infinity}).on('line',line=>{
            let msg:Event;
            try { msg=JSON.parse(line); } catch { return; }
            if (!msg || msg.project!==this.project || msg.session!==this.session) return;
            const p=this.pending.get(msg.request);
            if (!p) return;
            if (['done','error','cancelled'].includes(msg.event)) {
                this.pending.delete(msg.request);
                this.cancelling.delete(msg.request);
                if(msg.event==='done') p.resolve(msg.result);
                else p.reject(new Error(msg.text));
            } else p.onEvent(msg);
        });
    }
    call(op:string,params:Row={},onEvent:(e:Event)=>void=()=>{}) {
        const request=id();
        const promise=new Promise<Row>((resolve,reject)=>{
            if(this.closed) return reject(new Error('엔진에 다시 연결하세요.'));
            this.pending.set(request,{op,resolve,reject,onEvent});
            this.write({op,params,request});
        });
        return {request,promise};
    }
    private write(row:Row) {
        this.child.stdin!.write(JSON.stringify({...row,session:this.session,project:this.project})+'\n');
    }
    confirmLocal(e:Event,params:Row){
        const op=this.pending.get(e.request)?.op;
        if(this.closed||this.cancelling.has(e.request)||!op||!['localAction','catalogAction'].includes(op)||
           e.session!==this.session||e.project!==this.project||e.event!=='localApproval'||e.binding.op!==op||
           e.binding.session!==this.session||e.binding.project!==this.project||e.binding.request!==e.request||
           JSON.stringify(params)!==e.preview||hash(e.preview)!==e.binding.digest)throw Error('로컬 작업 승인 만료');
        (this.child.stdio[3] as Writable).write(JSON.stringify({...e.binding,credential:'approved'})+'\n');
    }
    consent(e:Event,credential:string){
        if(this.closed||this.cancelling.has(e.request)||!this.pending.has(e.request)||e.event!=='transfer'||
           e.session!==this.session||e.project!==this.project||e.binding.request!==e.request||
           e.binding.project!==this.project||e.binding.session!==this.session||
           hash(e.preview)!==e.binding.digest||e.binding.simulated)throw Error('외부 전송 요청 만료');
        (this.child.stdio[3] as Writable).write(JSON.stringify({...e.binding,credential})+'\n');
    }
    approve(e:Event) {
        const op=this.pending.get(e.request)?.op;
        if(this.closed || this.cancelling.has(e.request) || !op || !['apply','undo','recover','buffer'].includes(op) || e.binding.kind!==op
            || e.session!==this.session || e.project!==this.project || e.event!=='approval' ||
            e.binding.displayHash!==hash(e.diff)) throw Error('만료되었거나 일치하지 않는 승인 요청');
        (this.child.stdio[3] as Writable).write(JSON.stringify({
            request:e.request,project:this.project,session:this.session,...e.binding})+'\n');
    }
    cancel(target:string) {
        if(!this.closed && this.pending.has(target)){
            this.cancelling.add(target);
            this.write({op:'cancel',request:id(),params:{target}});
        }
    }
    private rejectAll(message:string) {
        for(const p of this.pending.values()) p.reject(Error(message));
        this.pending.clear();
    }
    dispose(){
        if(this.closed)return;
        this.closed=true;
        this.write({op:'close',request:id()});
        this.child.stdin!.end();
        (this.child.stdio[3] as Writable).end();
        this.rejectAll('세션 종료');
    }
}

// A project, folder or language override must never supply execution permission.
export function userPermission(entry:{globalValue?:unknown}|undefined):boolean|undefined {
    const value=entry?.globalValue;
    return value===undefined?undefined:value===true;
}

export function executionEnv(env:NodeJS.ProcessEnv,permission?:boolean):NodeJS.ProcessEnv{
    const fixture=env.QAGENT_DEV_FIXTURE==='1';
    const legacy=env.QAGENT_ALLOW_MODEL_EXECUTION;
    const grant=permission===undefined?legacy==='1':permission===true;
    const enabled=grant && (legacy===undefined||legacy==='1') &&
        (env.QAGENT_CPU_ONLY??'0')==='0' && (env.QAGENT_DEV_FIXTURE??'0')==='0' &&
        (env.QAGENT_DISABLE_MODEL_EXECUTION??'0')==='0';
    return {
        QAGENT_DISABLE_MODEL_EXECUTION:enabled?'0':'1',QAGENT_ALLOW_MODEL_EXECUTION:enabled?'1':'0',
        QAGENT_CPU_ONLY:env.QAGENT_CPU_ONLY==='1'?'1':'0',QAGENT_DEV_FIXTURE:fixture?'1':'0',TOKENIZERS_PARALLELISM:'false',
        ...(enabled?{CUDA_VISIBLE_DEVICES:env.CUDA_VISIBLE_DEVICES,NVIDIA_VISIBLE_DEVICES:env.NVIDIA_VISIBLE_DEVICES}:
            {CUDA_VISIBLE_DEVICES:'',NVIDIA_VISIBLE_DEVICES:'void',OMP_NUM_THREADS:'1',MKL_NUM_THREADS:'1',OPENBLAS_NUM_THREADS:'1'})
    };
}

export function documentInfo(v:Version) {
    return {uri:v.uri,body:v.body,version:v.version,instance:v.instance,eol:v.eol};
}
export function bufferTarget(v:Proposal,docs:Snapshot,autoSave:string,reviewed:boolean){
    const file=v.files[0];
    if(v.rejected||v.files.length!==1||!file?.before||!file.path.endsWith('.py')||!safePath(file.path))
        throw Error('저장된 Python 파일 한 개만 버퍼 적용이 가능합니다. 전체 패치를 사용하세요.');
    const doc=docs.get(file.path);
    if(!doc||doc.dirty)throw Error('제안 전에 저장된 문서를 열어 두세요. 미저장 편집은 보존합니다.');
    if(autoSave!=='off')throw Error('자동 저장 상태에서 버퍼 적용을 차단했습니다. 패치 내보내기를 사용하세요.');
    if(!reviewed)throw Error('이 버전의 원본 비교 Diff를 먼저 여세요.');
    return doc;
}
