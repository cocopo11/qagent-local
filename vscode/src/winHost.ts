import {createHash} from 'node:crypto';
import {spawn,ChildProcess,ChildProcessWithoutNullStreams} from 'node:child_process';
import {lstat,readFile,readdir,realpath} from 'node:fs/promises';
import {win32 as path} from 'node:path';
import {executionEnv} from './execution';
import {ModelPipe} from './winModel';

export type Row=Record<string,any>;
export const setupHint='공식 64비트 Python 3.12 또는 3.13을 기본 위치에 설치해 주세요. 3.14도 지원합니다. 설치 후 VS Code를 다시 열고 설치 진단을 선택하세요.';
export function relative(root:string,file:string){
    const local=/^[a-z]:\\/i;
    if(!local.test(root)||!local.test(file)||root.length<=3||path.normalize(file)!==file)return;
    const rel=path.relative(root,file).replaceAll('\\','/');
    if(!rel||/[:\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/.test(rel)||
       rel.split('/').some(part=>!part||/[. ]$/.test(part)))return;
    return rel;
}
export function candidates(local:string,programs:string){
    const rows:string[]=[];
    for(const minor of [13,12,14]){
        const dir='Python3'+minor;
        if(local)rows.push(path.join(local,'Programs','Python',dir,'python.exe'),
            path.join(local,'Python','pythoncore-3.'+minor+'-64','python.exe'));
        if(programs)rows.push(path.join(programs,dir,'python.exe'));
    }
    return rows;
}
async function plain(name:string,dir=false,systemBinary=false){
    if(!/^[a-z]:\\/i.test(name)||path.normalize(name)!==name||
        (await realpath(name)).toLowerCase()!==name.toLowerCase())throw Error('설치 경로 링크를 확인하세요.');
    for(let p=name;p!==path.dirname(p);p=path.dirname(p)){
        const st=await lstat(p);
        if(st.isSymbolicLink()||(p===name&&!dir?!st.isFile()||(!systemBinary&&st.nlink!==1):!st.isDirectory()))
            throw Error('링크나 별칭 경로에서는 실행할 수 없습니다.');
    }
}
const sha=(b:Buffer)=>createHash('sha256').update(b).digest('hex');
async function integrity(engine:string){
    const pin=require('./builtin.json');
    await plain(engine,true);
    const data=await readFile(path.join(engine,'manifest.json'));
    if(sha(data)!==pin.digest)throw Error('분석기 목록이 손상되었습니다. VSIX를 다시 설치하세요.');
    const manifest=JSON.parse(data.toString());
    if(manifest.target!=='win32-x64'||manifest.version!==pin.version)throw Error('Windows x64 패키지를 설치하세요.');
    const expected=new Map<string,string>(Object.entries(manifest.files));
    expected.set('manifest.json',pin.digest);
    async function walk(dir:string){
        for(const f of await readdir(dir,{withFileTypes:true})){
            const full=path.join(dir,f.name);
            if(f.isDirectory()){await plain(full,true);await walk(full);continue;}
            await plain(full);
            const key=relative(engine,full);
            if(!key||!f.isFile()||!expected.has(key)||(await lstat(full)).size>1024*1024||
               sha(await readFile(full))!==expected.get(key))throw Error('분석기 무결성 오류 · VSIX를 다시 설치하세요.');
            expected.delete(key);
        }
    }
    await walk(engine);
    if(expected.size)throw Error('분석기 파일 누락 · VSIX를 다시 설치하세요.');
}

const flags=['-I','-B','-S','-X','utf8'];
// No PATH or launcher lookup. Neither a project setting nor a document can select an executable.
export function gpuPermitted(env:NodeJS.ProcessEnv){
    return (env.QAGENT_ALLOW_GPU??'1')==='1' && (env.CUDA_VISIBLE_DEVICES??'0')==='0'
        && ['0','all'].includes(env.NVIDIA_VISIBLE_DEVICES??'0');
}

export type StoreProgress=(label:string,done:number,total:number)=>void;
export type StoreOp='status'|'verify'|'install'|'reset'|'removeRuntime'|'removeModel';

// One bounded request. No progress line is a command or a server response.
export function storeTask(child:ChildProcessWithoutNullStreams,data:Row,guard:()=>void,
                          signal:AbortSignal,report:StoreProgress):Promise<Row>{
    return new Promise((resolve,reject)=>{
        let buffer='',result:Row|undefined,finished=false;
        const timer=setTimeout(()=>fail('모델 관리 응답이 지연되어 중단했습니다.'),120000);
        const cancel=()=>fail('관리 작업을 중단했습니다. 설치를 다시 선택하면 받은 GGUF를 이어받습니다.');
        function end(){
            finished=true;
            clearTimeout(timer);
            signal.removeEventListener('abort',cancel);
        }
        function fail(reason='모델 관리 응답을 확인할 수 없습니다.'){
            if(finished)return;
            end();
            if(child.exitCode===null&&!child.killed)child.kill();
            reject(Error(reason));
        }
        for(const stream of [child,child.stdin,child.stdout])stream.once('error',()=>fail());
        child.stderr.resume();
        child.stdout.setEncoding('utf8');
        child.stdout.on('data',(chunk:string)=>{
            if(finished)return;
            buffer+=chunk;
            if(buffer.length>131072)return fail();
            try{
                guard();
                let i;
                while((i=buffer.indexOf('\n'))>=0){
                    if(result)return fail();
                    const row=JSON.parse(buffer.slice(0,i));
                    buffer=buffer.slice(i+1);
                    if(row.error)return fail(String(row.error).slice(0,300));
                    if(typeof row.progress==='string'){
                        if(![row.done,row.total].every(Number.isSafeInteger)||row.done<0||
                           row.done>row.total||row.progress.length>160)return fail();
                        timer.refresh();
                        report(row.progress,row.done,row.total);
                    }else if(row.profile===data.profile&&/^[a-f0-9]{64}$/.test(row.stamp)){
                        result=row;
                    }else return fail();
                }
            }catch{fail();}
        });
        child.once('close',code=>{
            if(finished)return;
            try{guard();}catch{return fail();}
            if(code!==0||buffer||!result)return fail();
            end();
            resolve(result);
        });
        signal.addEventListener('abort',cancel,{once:true});
        if(signal.aborted)return cancel();
        child.stdin.end(JSON.stringify(data)+'\n','utf8');
    });
}

export class Native {
    private children=new Set<ChildProcess>();
    private closed=false;
    private python='';
    private env:NodeJS.ProcessEnv;
    constructor(private engine:string,private folders:()=>string[]){
        const system=process.env.SystemRoot||'';
        this.env={SystemRoot:system,WINDIR:system,PATH:path.join(system,'System32'),
            TEMP:process.env.TEMP,TMP:process.env.TMP,LOCALAPPDATA:process.env.LOCALAPPDATA,
            USERPROFILE:process.env.USERPROFILE,ProgramFiles:process.env.ProgramFiles,
            QAGENT_CPU_ONLY:'1',QAGENT_DISABLE_MODEL_EXECUTION:'1',QAGENT_ALLOW_MODEL_EXECUTION:'0',
            CUDA_VISIBLE_DEVICES:'',NVIDIA_VISIBLE_DEVICES:'void',HF_HUB_OFFLINE:'1'};
    }
    private run(exe:string,args:string[],input:string,extra:NodeJS.ProcessEnv={}){
        if(this.closed)throw Error('분석기를 종료했습니다.');
        return new Promise<string>((resolve,reject)=>{
            const child=spawn(exe,args,{cwd:this.engine,env:{...this.env,...extra},windowsHide:true,shell:false});
            this.children.add(child);
            let size=0,problem='';
            const chunks:Buffer[]=[];
            const stop=(why:string)=>{problem=why;child.kill();};
            const timer=setTimeout(()=>stop('시간 한도 초과 · 더 작은 폴더를 선택하세요.'),30000);
            child.stdout.on('data',(b:Buffer)=>{
                size+=b.length;
                if(size>6*1024*1024)stop('결과가 큽니다. 함수 하나를 선택하세요.');else chunks.push(b);
            });
            child.stderr.resume();
            child.once('error',()=>{problem='분석기를 시작하지 못했습니다. 설치 상태를 확인하세요.';});
            child.stdin.on('error',()=>{problem='분석기 입력을 전달하지 못했습니다.';});
            child.once('close',code=>{
                clearTimeout(timer);
                this.children.delete(child);
                if(problem||code!==0)reject(Error(problem||'분석기를 실행하지 못했습니다. Python 설치를 확인하세요.'));
                else resolve(Buffer.concat(chunks).toString('utf8'));
            });
            child.stdin.end(input,'utf8');
        });
    }
    private async interpreter(){
        if(process.platform!=='win32'||process.arch!=='x64')throw Error('Windows 11 x64 로컬 창에서 사용하세요.');
        await integrity(this.engine);
        const ps=path.join(this.env.SystemRoot!,'System32','WindowsPowerShell','v1.0','powershell.exe');
        // Windows services the fixed System32 binary with WinSxS hard links.
        await plain(ps,false,true);
        let found=false;
        for(const exe of candidates(this.env.LOCALAPPDATA||'',this.env.ProgramFiles||'')){
            if(this.folders().some(root=>relative(root,exe)||root.length<=3))continue;
            try{await plain(exe);}catch{continue;}
            found=true;
            const minor=path.basename(path.dirname(exe)).match(/^(?:python3|pythoncore-3\.)(12|13|14)(?:-64)?$/i)?.[1];
            if(!minor)continue;
            const dll=path.join(path.dirname(exe),'python3'+minor+'.dll');
            try{
                await plain(dll);
                const sig=async(p:string)=>{const f=await lstat(p);return [f.dev,f.ino,f.size,f.mtimeMs,f.ctimeMs].join('-');};
                const mark=exe+await sig(exe)+await sig(dll);
                if(this.python!==mark){
                    const cmd="$ErrorActionPreference='Stop'; foreach($p in @($env:QA_EXE,$env:QA_DLL)) { $s=Microsoft.PowerShell.Security\\Get-AuthenticodeSignature -LiteralPath $p; if($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch '^CN=Python Software Foundation,'){exit 2} }; 'OK'";
                    if((await this.run(ps,['-NoProfile','-NonInteractive','-Command',cmd],'',{QA_EXE:exe,QA_DLL:dll})).trim()!=='OK')continue;
                    this.python=mark;
                }
                return exe;
            }catch{continue;}
        }
        throw Error((found?'공식 Python 서명을 확인할 수 없습니다. ':'')+setupHint);
    }
    async call(body:Row){
        const exe=await this.interpreter();
        if(this.closed)throw Error('종료된 분석기입니다.');
        const answer=await this.run(exe,[...flags,path.join(this.engine,'agent','windows.py')],JSON.stringify(body));
        let result:Row;
        try{result=JSON.parse(answer);}catch{throw Error('분석기 응답을 읽지 못했습니다.');}
        if(result.error)throw Error(result.error);
        return result;
    }
    async manage(permission:()=>boolean|undefined,signal:AbortSignal,folder:string,profile:'cpu'|'cuda',
                 operation:StoreOp,stamp:string,report:StoreProgress){
        const install=operation==='install';
        const guard=()=>{
            if(this.closed||signal.aborted||executionEnv(process.env,permission()).QAGENT_ALLOW_MODEL_EXECUTION!=='1')
                throw Error('모델 관리가 차단되었습니다. 실행 허용과 작업 폴더를 확인하세요.');
            if(install&&[process.env.HF_HUB_OFFLINE,process.env.TRANSFORMERS_OFFLINE].some(v=>v!==undefined&&v!=='0'))
                throw Error('오프라인 설정으로 다운로드가 차단되었습니다.');
        };
        guard();
        const exe=await this.interpreter();
        guard();
        const child=spawn(exe,[...flags,path.join(this.engine,'agent','win_install.py')],{
            cwd:this.engine,windowsHide:true,shell:false,env:{...this.env,QAGENT_STORE_ACTION:operation,
            QAGENT_ALLOW_GPU:'0',HF_HUB_OFFLINE:install?'0':'1',QAGENT_ALLOW_MODEL_EXECUTION:'1',
            QAGENT_CPU_ONLY:'0',QAGENT_DISABLE_MODEL_EXECUTION:'0'}});
        this.children.add(child);
        child.once('close',()=>this.children.delete(child));
        return storeTask(child,{folder,profile,operation,stamp},guard,signal,report);
    }
    model(permission:()=>boolean|undefined,stopped:()=>void,gpu=false){
        return this.coordinator(permission,stopped,gpu,false);
    }
    diagnostic(permission:()=>boolean|undefined){
        return this.coordinator(permission,()=>{},true,true);
    }
    attach(permission:()=>boolean|undefined,stopped:()=>void){
        return this.coordinator(permission,stopped,false,false,true);
    }
    private async coordinator(permission:()=>boolean|undefined,stopped:()=>void,gpu:boolean,diagnostic:boolean,attach=false){
        const guard=()=>{
            const allowed=executionEnv(process.env,permission());
            if((gpu||attach)&&!gpuPermitted(process.env))throw Error('환경 설정으로 GPU 사용이 차단됐습니다.');
            if(this.closed||allowed.QAGENT_ALLOW_MODEL_EXECUTION!=='1')
                throw Error('모델 실행이 차단되어 있습니다. 명령 팔레트에서 QAgent: 모델 실행 허용을 확인하세요.');
        };
        guard();
        const exe=await this.interpreter();
        guard();
        const script=attach?'win_attach.py':diagnostic?'win_diagnose.py':'win_model.py';
        const child=spawn(exe,[...flags,path.join(this.engine,'agent',script)],{
            cwd:this.engine,windowsHide:true,shell:false,env:{...this.env,
            QAGENT_GPU_DIAGNOSTIC:diagnostic?'1':'0',QAGENT_ATTACH_ONLY:attach?'1':'0',
            QAGENT_ALLOW_GPU:gpu?'1':'0',CUDA_VISIBLE_DEVICES:gpu?'0':'',NVIDIA_VISIBLE_DEVICES:gpu?'0':'void',
            QAGENT_ALLOW_MODEL_EXECUTION:'1',QAGENT_CPU_ONLY:'0',QAGENT_DISABLE_MODEL_EXECUTION:'0'}});
        this.children.add(child);
        child.once('close',()=>this.children.delete(child));
        return new ModelPipe(child,guard,stopped,diagnostic);
    }
    async isolated(payload:Row,guard:()=>void=()=>{}){
        guard();
        await integrity(this.engine);
        const wsl=path.join(this.env.SystemRoot!,'System32','wsl.exe');
        await plain(wsl,false,true);
        guard();
        const raw=await this.run(wsl,['--cd',this.engine,'--exec','/usr/bin/python3','-IBS',
            'agent/win_isolate.py'],JSON.stringify(payload));
        const result=JSON.parse(raw);
        if(result.error)throw Error(result.error);
        return result;
    }
    dispose(){
        this.closed=true;
        for(const child of this.children)child.kill();
    }
}
