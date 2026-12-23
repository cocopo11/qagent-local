import * as vs from 'vscode';
import {win32 as path} from 'node:path';
import {sha as digest,matchSaved,newCopy,readCopy,recoveryKey,storeCopy} from './winRecovery';
import {lstat} from 'node:fs/promises';
import {Native,relative,Row,gpuPermitted,StoreOp} from './winHost';
import {chooseScope,saved} from './winReview';
import {gpuNotice} from './winGpu';
import {ModelPipe,checkResult,sameDocument,projectSummary} from './winModel';
import {executionEnv,userPermission} from './execution';

const ws=vs.workspace,win=vs.window,ns='qagentLocal';
const names:Record<string,string>={review:'코드 리뷰',fix:'수정 제안',generate:'함수 구현'};
type Source={doc:vs.TextDocument,version:number,body:string,folder:string,path:string,stamp:string};
type Draft=Source&{original:string,candidate:string,after:string,explanation:string,expires:number,passed?:string,project?:string};
type Undo=Source&{after:string};
type UI={secrets?:vs.SecretStorage,post:(data:Row)=>void,folder:()=>string,preview:(name:string,text:string)=>vs.Uri,
         diff:(name:string,a:string,b:string)=>Thenable<unknown>};

export const aiActions=['modelStart','modelManage','modelAttach','gpuDiagnose','reviewFiles','gitReview','review','fix','generate','compareExamples','isolated','applyBuffer','undoBuffer','proposalDiff','projectTests','restoreSaved','deleteSaved'];

export class WinAI {
    private pipe?:ModelPipe;
    private job?:AbortController;
    private folder='';
    private endpoint='';
    private epoch=0;
    private draft?:Draft;
    private undo?:Undo;
    private caseVersion=0;
    constructor(private native:Native,private ui:UI){}
    private permission=()=>userPermission(ws.getConfiguration(ns).inspect<boolean>('allowModelExecution'));
    private allowed(){
        return executionEnv(process.env,this.permission()).QAGENT_ALLOW_MODEL_EXECUTION==='1';
    }
    private assertCurrent(epoch:number){
        if(epoch!==this.epoch||!ws.isTrusted||vs.env.remoteName||process.platform!=='win32'||process.arch!=='x64'||
            this.ui.folder()!==this.folder||!this.allowed())throw Error('모델 연결과 작업 폴더를 다시 확인하세요.');
    }
    state(message?:string,locations?:Row[]){
        let hasFolder=false;
        try{hasFolder=ws.isTrusted&&!vs.env.remoteName&&!!this.ui.folder();}catch{ /* Empty or multi-root window. */ }
        this.ui.post({ai:{endpoint:this.endpoint,allowed:this.allowed(),hasFolder,
            attached:this.endpoint.startsWith('기존 서버 · '),canAttach:this.allowed()&&gpuPermitted(process.env)&&!this.pipe,
            canDiagnose:this.allowed()&&gpuPermitted(process.env)&&ws.isTrusted&&!vs.env.remoteName&&!this.pipe,
            proposal:!!this.draft,
            examples:!!this.draft?.passed,checked:!!this.draft?.passed&&this.draft.project!=='',undo:!!this.undo,message,locations}});
    }
    stop(){
        this.epoch++;
        this.job?.abort();
        const old=this.pipe;
        this.pipe=undefined;
        this.endpoint='';
        this.folder='';
        this.draft=undefined;
        old?.close();
        this.state('연결과 대기 중인 요청을 종료했습니다.');
    }
    async permissionCommand(enable:boolean){
        if(enable){
            if(!ws.isTrusted||vs.env.remoteName||executionEnv(process.env,true).QAGENT_ALLOW_MODEL_EXECUTION!=='1')
                throw Error('신뢰 상태와 CPU 전용·모의 실행·환경 잠금을 확인하세요.');
            if(await win.showWarningMessage('이 컴퓨터에서 QAgent 모델 실행을 허용할까요?',
                {modal:true,detail:'이 호스트의 모든 신뢰한 프로젝트에 적용됩니다. 모델 시작과 함수 전송은 별도 승인합니다.'},
                '실행 허용')!=='실행 허용')return;
        }else this.stop();
        await ws.getConfiguration(ns).update('allowModelExecution',enable,vs.ConfigurationTarget.Global);
        this.state();
    }
    private async diagnose(){
        if(this.pipe||this.endpoint)throw Error('진단 전에 현재 세션을 종료하세요.');
        const epoch=this.epoch;
        this.folder=this.ui.folder();
        const authorize=()=>{
            this.assertCurrent(epoch);
            if(!gpuPermitted(process.env))throw Error('환경 설정으로 GPU 진단이 차단됐습니다.');
            return this.permission();
        };
        authorize();
        const label='한 번 진단';
        const consent=await win.showWarningMessage('Windows GPU 점유 상태를 한 번 확인할까요?',{modal:true,
            detail:'기본 WSL2 공유 잠금을 확인하고 Windows의 자원과 프로세스 유형을 조회합니다. '+
                '계산 프로세스가 있으면 GPU 엔진 활동을 약 2초간 측정합니다. '+
                '프로세스 이름과 ID는 저장하지 않습니다. 모델은 시작하지 않습니다.'},label);
        if(consent!==label){this.state('GPU 진단을 취소했습니다.');return;}
        authorize();
        this.state('GPU 점유 상태를 확인하고 있습니다…');
        let pipe:ModelPipe|undefined;
        try{
            pipe=await this.native.diagnostic(authorize);
            authorize();
            this.pipe=pipe;
            const row=await pipe.request({op:'diagnose'},30000);
            authorize();
            this.pipe=undefined;
            this.state(gpuNotice(row.diagnostic,true));
        }catch(e){
            if(epoch===this.epoch)throw e;
        }finally{
            if(this.pipe===pipe)this.pipe=undefined;
            pipe?.close();
        }
    }
    private async attach(){
        if(this.pipe||this.endpoint)throw Error('먼저 현재 세션을 종료하세요.');
        const epoch=this.epoch;
        this.folder=this.ui.folder();
        const authorize=()=>{
            this.assertCurrent(epoch);
            if(!gpuPermitted(process.env))throw Error('환경 설정으로 기존 서버 연결이 차단됐습니다.');
            return this.permission();
        };
        authorize();
        const selected=await win.showOpenDialog({canSelectMany:false,canSelectFiles:true,canSelectFolders:false,
            openLabel:'사용자가 실행한 llama-server.exe 확인',filters:{'llama-server.exe':['exe']}});
        if(!selected?.length)return;
        authorize();
        const file=selected[0];
        if(file.scheme!=='file'||file.authority||relative(this.folder,file.fsPath)||
           path.basename(file.fsPath).toLowerCase()!=='llama-server.exe')
            throw Error('프로젝트 밖의 로컬 llama-server.exe를 선택하세요.');
        const port=await win.showInputBox({title:'기존 서버 연결 · 127.0.0.1',value:'8080',
            prompt:'내가 실행한 서버의 포트 번호만 입력하세요. 외부 주소는 사용할 수 없습니다.',
            validateInput:v=>/^[1-9]\d{3,4}$/.test(v)&&Number(v)>=1024&&Number(v)<=65535?undefined:'1024~65535 사이의 포트 번호가 필요합니다.'});
        if(!port)return;
        authorize();
        const alias=await win.showInputBox({title:'서버에 로드된 모델',prompt:'llama.cpp 서버의 --alias 값 또는 단일 모델 ID',
            placeHolder:'예를 들어 qwen-local',validateInput:v=>/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/.test(v)?
                undefined:'영문·숫자로 시작하는 128자 이내의 별칭을 입력하세요. 점, 밑줄, 하이픈을 사용할 수 있습니다.'});
        if(!alias)return;
        authorize();
        this.state('실행 파일과 포트 소유자를 확인하고 있습니다…');
        const pipe=await this.native.attach(authorize,()=>{if(this.pipe===pipe)this.stop();});
        try{
            authorize();
            this.pipe=pipe;
            const info=await pipe.request({folder:this.folder,exe:file.fsPath,port:Number(port),alias},60000);
            authorize();
            if(info.profile!=='attach'||!(/^[a-f0-9]{64}$/.test(info.pin)&&/^[a-f0-9]{64}$/.test(info.binary)))
                throw Error('기존 서버 지문을 확인할 수 없습니다.');
            const caption='기존 서버 연결';
            const label='127.0.0.1:'+port;
            const choice=await win.showWarningMessage('사용 중인 로컬 llama.cpp 서버에 연결할까요?',{modal:true,
                detail:[label+' · '+alias,file.fsPath,'실행 파일 SHA-256 '+info.binary,
                '신뢰하는 전용 서버인지, 다른 GPU 작업에 영향이 없는지 확인하세요.',
                'WSL2 공유 잠금 및 작업 검사 후 인증과 모델 정보만 확인합니다. GPU 사용 여부와 메모리는 서버에서 관리합니다.',
                '서버가 요청을 기록할 수 있습니다. 함수 전송은 매번 승인하며 연결을 해제해도 서버는 계속 실행됩니다.'].join('\n')},caption);
            if(choice!==caption){pipe.close();return;}
            authorize();
            const key=await win.showInputBox({title:'기존 서버 인증 · '+label,password:true,
                prompt:'이 로컬 서버 전용 키를 입력하세요. 세션이 끝나면 보관하지 않습니다.',
                validateInput:v=>/^[!-~]{16,256}$/.test(v)&&!v.includes(',')?undefined:'공백과 쉼표를 제외한 ASCII 문자 16~256자가 필요합니다.'});
            if(!key){pipe.close();return;}
            authorize();
            this.state('공유 잠금과 로컬 서버 인증을 확인하고 있습니다…');
            const live=await pipe.request({attach:info.pin,key},45000);
            authorize();
            if(live.profile!=='attach'||live.endpoint!==label||live.alias!==alias)throw Error('서버 정보가 변경되었습니다.');
            this.endpoint='기존 서버 · '+label+' · '+alias;
            this.state('연결했습니다. GPU 사용 여부는 서버에서 확인하세요. 연결 해제 후에도 서버는 실행됩니다.');
        }catch(e){pipe.close();throw e;}
    }
    private async chooseProfile(title:string){
        const choice=await win.showQuickPick([
            {label:'CPU',description:'CPU 전용 llama.cpp · 2스레드'},
            {label:'CUDA',description:'실험용 · RTX 5090 한 장, Qwen4 고정 모델, WSL2 잠금 필요'}
        ],{title,ignoreFocusOut:true});
        if(choice)return choice.label==='CUDA'?'cuda' as const:'cpu' as const;
    }
    private async manage(){
        if(this.pipe||this.endpoint||this.job)throw Error('현재 세션을 먼저 종료하세요.');
        const epoch=this.epoch;
        this.folder=this.ui.folder();
        const permission=()=>{this.assertCurrent(epoch);return this.permission();};
        permission();
        const profile=await this.chooseProfile('설치 및 관리 · CPU와 CUDA는 같은 Qwen4 모델을 공유합니다');
        if(!profile)return;
        const label=profile.toUpperCase();
        const size=(n:number)=>n>=2**30?(n/2**30).toFixed(2)+' GiB':Math.ceil(n/2**20)+' MiB';
        const run=async(op:StoreOp,stamp:string,title:string)=>{
            permission();
            const controller=this.job=new AbortController();
            try{
                const result=await win.withProgress({location:vs.ProgressLocation.Notification,title,
                    cancellable:['install','verify'].includes(op)},async(progress,token)=>{
                    const cancel=token.onCancellationRequested(()=>controller.abort());
                    try{
                        if(token.isCancellationRequested)controller.abort();
                        return await this.native.manage(permission,controller.signal,this.folder,profile,op,stamp,
                            (name,done,total)=>progress.report({message:name+(total?' · '+(100*done/total).toFixed(1)+
                                '% · '+size(done)+' / '+size(total):'')}));
                    }finally{cancel.dispose();}
                });
                permission();
                return result;
            }finally{if(this.job===controller)this.job=undefined;}
        };
        const s=await run('status','','QAgent · 저장 공간 확인');
        const summary=[
            'Qwen4 · '+size(s.modelStored)+' / '+size(s.modelBytes)+(s.modelReady?' · 조각 있음':''),
            label+' · '+size(s.runtimeStored)+(s.runtimeReady?' · 파일 있음':''),
            '여유 '+size(s.free)
        ].join('   ');
        const choices:{label:string,description:string,op:StoreOp|'start'}[]=[];
        if(s.ready){
            choices.push({op:'start',label:label+'로 시작',description:'전체 파일 검사 후 별도 승인'},
                         {op:'verify',label:'무결성 검사',description:'실행 없이 모델과 모든 DLL의 SHA-256 대조'});
        }else{
            choices.push({op:'install',label:s.hasModel||s.hasRuntime?'설치 계속하기':'모델과 실행 환경 설치',
                description:'최대 '+size(s.transfer)+' 전송 · '+size(s.required)+' 여유 권장'});
        }
        if(s.hasPartial)choices.push({op:'reset',label:'중간본 정리',description:'미완료 파일만 삭제 · GGUF '+size(s.partBytes)});
        if(s.hasRuntime)choices.push({op:'removeRuntime',label:label+' 실행 환경 삭제',description:'공유 GGUF 보존'});
        if(s.hasModel)choices.push({op:'removeModel',label:'공유 모델 삭제',description:'CPU와 CUDA에서 사용하는 관리 GGUF'});
        choices.push({op:'status',label:'저장 위치와 출처',description:s.location});
        const action=await win.showQuickPick(choices,{title:summary,placeHolder:'파일 유무 기준입니다. 시작 전 SHA-256을 확인합니다.',ignoreFocusOut:true});
        if(!action)return;
        permission();
        const op=action.op;
        const source=[s.location, s.model+' · '+s.license, s.repo+' @ '+s.revision,
            'ggml-org/llama.cpp b13435 · Windows x64 · '+label, ...s.runtime].join('\n');
        if(op==='status'){this.state(summary+'\n'+source);return;}
        if(op==='start')return this.start({profile,stamp:s.stamp});
        if(op==='install'){
            if(s.required>s.free)throw Error('공간이 부족합니다. 필요 '+size(s.required)+' · 여유 '+size(s.free)+'\n'+s.location);
            const yes='다운로드 및 설치';
            if(await win.showWarningMessage('이 컴퓨터에 Qwen4와 '+label+' 실행 환경을 설치할까요?',{modal:true,
                detail:[source,'모델 전체 '+size(s.modelBytes)+' · 이번 전송 최대 '+size(s.transfer),
                    '필요한 여유 '+size(s.required)+' · 현재 여유 '+size(s.free),
                    profile==='cuda'?'시작하려면 RTX 5090 한 장, WSL2와 확장 설치 드라이브의 여유 공간 15 GiB 초과가 필요합니다.':'큰 모델입니다. CPU 메모리와 디스크 속도에 따라 응답이 오래 걸릴 수 있습니다.',
                    'Hugging Face와 GitHub 공식 배포 경로에서 받습니다. GGUF 중간본은 이어받습니다.',
                    '이미 파일이 있다면 수동 선택을 이용해 중복 다운로드를 피할 수 있습니다.',
                    '프로젝트 내용은 보내지 않습니다. 설치 후 실행은 별도 승인합니다.'].join('\n')},yes)!==yes){
                this.state('설치를 취소했습니다.');return;
            }
        }else if(op!=='verify'){
            const scope=op==='reset'?'공유 GGUF와 '+label+' 실행 환경의 중간본만 삭제합니다.':
                op==='removeRuntime'?label+' 실행 환경 '+size(s.runtimeStored)+'를 삭제합니다. 모델은 보존합니다.':
                    '두 실행 방식이 공유하는 GGUF와 중간본 '+size(s.modelStored)+'를 삭제합니다.';
            const yes='영구 삭제';
            if(await win.showWarningMessage(action.label+'를 진행할까요?',{modal:true,
                detail:[s.location,scope,'수동 선택 파일과 외부 캐시는 보존합니다. 삭제를 취소할 수 없습니다.'].join('\n')},yes)!==yes){
                this.state('삭제를 취소했습니다.');return;
            }
        }
        const result=await run(op,s.stamp,'QAgent · '+action.label);
        if(op==='install'){
            this.state('설치를 마쳤습니다. 모델 설치 및 관리에서 '+label+'로 시작할 수 있습니다.');
            const yes=label+' 시작 준비';
            if(await win.showInformationMessage('설치와 파일 검사가 끝났습니다. 시작 승인을 준비할까요?',yes)===yes){
                permission();
                return this.start({profile,stamp:result.stamp});
            }
        }else this.state(op==='verify'?'관리 모델과 '+label+' 실행 환경의 SHA-256이 모두 일치합니다.':
            action.label+' 완료 · 남은 공간 '+size(result.free));
    }
    private async start(managed?:{profile:'cpu'|'cuda',stamp:string}){
        this.stop();
        const epoch=this.epoch;
        this.folder=this.ui.folder();
        if(!this.allowed())throw Error('명령 팔레트에서 QAgent: 모델 실행 허용을 먼저 선택하세요. CPU 전용 환경에서는 사용할 수 없습니다.');
        const profile=managed?.profile??await this.chooseProfile('이번 세션의 실행 방식');
        if(!profile)return;
        this.assertCurrent(epoch);
        const gpu=profile==='cuda';
        const pick=async(label:string,ext:string)=>{
            const rows=await win.showOpenDialog({canSelectMany:false,canSelectFolders:false,canSelectFiles:true,
                openLabel:label,filters:{[label]:[ext]}});
            if(!rows)return;
            this.assertCurrent(epoch);
            const file=rows[0];
            if(file.scheme!=='file'||file.authority||relative(this.folder,file.fsPath))throw Error('프로젝트 밖의 로컬 파일을 선택하세요.');
            return file.fsPath;
        };
        const exe=managed?undefined:await pick('신뢰하는 '+profile.toUpperCase()+'용 llama-server.exe 선택','exe');
        if(!managed&&!exe)return;
        const model=managed?undefined:await pick('보유한 GGUF 첫 파일 선택','gguf');
        if(!managed&&!model)return;
        this.state('실행 파일과 모델 조각의 SHA-256을 확인하고 있습니다…');
        const pipe=await this.native.model(()=>{this.assertCurrent(epoch);return this.permission();},()=>{
            if(this.pipe===pipe)this.stop();
        },gpu);
        if(epoch!==this.epoch){pipe.close();return;}
        this.pipe=pipe;
        try{
            const info=await pipe.request(managed?{folder:this.folder,profile,managed:true,stamp:managed.stamp}:
                {folder:this.folder,exe,model,profile},600000);
            this.assertCurrent(epoch);
            if(info.profile!==profile)throw Error('실행 방식 확인에 실패했습니다.');
            const caption=gpu?'GPU 검사 및 시작':'CPU 서버 시작';
            const ok=await win.showWarningMessage('선택한 로컬 프로그램을 실행할까요?',{modal:true,
                detail:[exe??info.exe,info.binary,model??info.model,info.first,
                '모델 '+info.parts+'조각 · 같은 폴더 DLL '+info.libraries+'개 · 전체 지문 '+info.pin,
                '신뢰하는 배포본인지 확인하세요. 사용자 권한으로 실행합니다. 127.0.0.1 전용 · 자동 다운로드 없음.',
                gpu?'기본 WSL2 공유 잠금과 작업, 장치 및 자원을 확인한 뒤 CUDA에 24개 레이어를 요청하고 코드 없이 1토큰을 시험합니다.\n'+
                    '계산 목록에 다른 앱이 있어도 시작할 수 있습니다. 다른 작업이 재개되면 GPU 메모리가 부족할 수 있습니다. '+
                    '보호할 학습이나 추론이 있다면 취소하세요. 메모리 할당 실패를 감지하면 QAgent가 시작한 서버만 종료합니다.':
                    'CPU 전용 · 2스레드'].join('\n')},caption);
            if(ok!==caption){pipe.close();return;}
            this.assertCurrent(epoch);
            this.state('로컬 모델을 불러오고 있습니다…');
            const live=await pipe.request({start:info.pin,profile,...(gpu?{gpuPolicy:'desktop-v1'}:{})},gpu?300000:210000);
            this.assertCurrent(epoch);
            if(live.profile!==profile)throw Error('서버 실행 방식이 다릅니다.');
            this.endpoint=profile.toUpperCase()+' · '+live.endpoint+' · '+path.basename(model??info.model);
            this.state('모델이 준비됐습니다. 저장한 함수에 커서를 두세요.');
        }catch(e){pipe.close();throw e;}
    }
    private async verify(s:Source,edited?:string){
        if(!ws.isTrusted||vs.env.remoteName||this.ui.folder()!==s.folder||s.doc.isClosed||
            s.doc.uri.scheme!=='file'||s.doc.uri.authority||relative(s.folder,s.doc.uri.fsPath)!==s.path)
            throw Error('검토한 문서와 폴더가 다릅니다.');
        const disk=await this.native.call({op:'locate',folder:s.folder,path:s.path,stamp:s.stamp});
        if(disk.body!==s.body||this.ui.folder()!==s.folder||!ws.isTrusted||s.doc.isClosed)
            throw Error('원본이 변경되었습니다.');
        this.validateDocument(s,edited);
    }
    private validateDocument(s:Source,edited?:string){
        if(edited===undefined)sameDocument(s.doc.getText(),s.body,s.doc.version,s.version,s.doc.isDirty);
        else if(!s.doc.isDirty||s.doc.version!==s.version||s.doc.getText()!==edited)
            throw Error('저장했다면 보관한 복원본을 확인하세요. 추가 편집은 VS Code의 실행 취소를 사용하세요.');
    }
    async proposalScope(){
        const epoch=this.epoch,d=this.current(epoch);
        await this.verify(d);
        if(this.current(epoch)!==d)throw Error('현재 검토 중인 변경안을 다시 확인하세요.');
        return {folder:d.folder,area:'proposal',paths:[d.path],stamp:d.stamp,after:d.after};
    }
    private async reviewSelection(mode:string,text:string,epoch:number){
        const check=()=>this.assertCurrent(epoch);
        const scope=await chooseScope(vs,this.native,this.folder,mode,check);
        if(!scope)return;
        const guard=()=>{check();saved(vs,scope);};
        guard();
        const input={op:'reviewContext',...scope,text};
        const ctx=await this.native.call(input);
        guard();
        const detail=JSON.stringify(ctx.messages,null,2);
        await win.showTextDocument(this.ui.preview('리뷰에 전송할 메시지.json',detail),{preview:true});
        guard();
        const yes='이번 한 번 전송';
        const decision=await win.showWarningMessage('선택한 자료를 로컬 모델에 보내 리뷰할까요?',{modal:true,
            detail:[this.endpoint,ctx.area+' · '+ctx.paths.length+'개 파일',...ctx.paths,
                '열린 문서에서 코드와 요구사항을 확인하세요. 이 요청으로 파일을 수정하지 않습니다.',
                '전송 내용 SHA-256 '+digest(detail)].join('\n')},yes);
        if(decision!==yes){this.state('리뷰 전송을 취소했습니다.');return;}
        guard();
        const current=await this.native.call(input);
        guard();
        if(current.proof!==ctx.proof||JSON.stringify(current.messages,null,2)!==detail)
            throw Error('미리보기 내용이 변경됐습니다. 다시 선택하세요.');
        this.state('선택한 '+ctx.paths.length+'개 파일의 리뷰 응답을 기다리고 있습니다.');
        const {answer}=await this.pipe!.request(ctx.messages);
        guard();
        const result=await this.native.call({...input,op:'reviewResult',proof:ctx.proof,answer});
        guard();
        this.state('AI 리뷰 원문 · '+ctx.area+'\n'+ctx.paths.join('\n')+'\n\n'+result.explanation,result.locations??[]);
    }
    private async ask(mode:string,text:string,epoch:number){
        const doc=win.activeTextEditor?.document;
        const editor=win.activeTextEditor;
        const rel=doc&&doc.uri.scheme==='file'&&!doc.uri.authority&&relative(this.folder,doc.uri.fsPath);
        if(!rel||!editor||!doc||doc.isDirty||!rel.toLowerCase().endsWith('.py'))
            throw Error('저장한 Python 파일의 함수 안에 커서를 두세요.');
        this.draft=undefined;
        this.state('전송할 함수와 요청을 준비합니다.');
        const version=doc.version;
        const payload={mode,text,cursor:editor.selection.active.line+1,path:rel,folder:this.folder};
        const ctx=await this.native.call({...payload,op:'context'});
        const source={doc,version,path:rel,folder:this.folder,body:ctx.body,stamp:ctx.stamp};
        this.assertCurrent(epoch);
        this.validateDocument(source);
        await win.showTextDocument(doc,{preview:false});
        const detail=JSON.stringify(ctx.messages,null,2);
        await win.showTextDocument(this.ui.preview('전송할 메시지.json',detail),{preview:true});
        const yes='이번 한 번 전송';
        if(await win.showWarningMessage(names[mode]+' · 선택한 함수와 요구사항을 전송할까요?',
            {modal:true,detail:this.endpoint+'\n'+rel+' · '+ctx.name+'\n'+
            '열린 문서에서 전체 전송 내용을 확인하세요. 검사 입력과 기대값은 제외합니다.\n'+detail},yes)!==yes){
            this.state('전송하지 않았습니다.');
            return;
        }
        await this.verify(source);
        this.assertCurrent(epoch);
        this.state('로컬 모델 응답 대기 중…');
        const {answer}=await this.pipe!.request(ctx.messages);
        this.assertCurrent(epoch);
        const out=await this.native.call({...payload,op:'proposal',stamp:ctx.stamp,answer});
        await this.verify(source);
        this.assertCurrent(epoch);
        if(mode==='review'){
            await win.showTextDocument(doc,{preview:false});
            this.assertCurrent(epoch);
            this.state('AI 리뷰 원문\n'+out.explanation,out.locations??[]);
            return;
        }
        if(digest(out.after)!==out.fingerprint)throw Error('변경안 지문 불일치');
        const draft={...source,original:ctx.original,candidate:out.candidate,after:out.after,
            explanation:out.explanation,expires:performance.now()+600000};
        await this.ui.diff(rel+' · '+names[mode],ctx.body,draft.after);
        this.assertCurrent(epoch);
        this.draft=draft;
        this.state(out.explanation+'\nDiff를 검토한 다음 검사 예시를 입력하세요. 유효 시간은 10분입니다.');
    }
    private current(epoch:number){
        this.assertCurrent(epoch);
        if(!this.draft||performance.now()>=this.draft.expires){
            this.draft=undefined;
            throw Error('검토 시간이 만료되었습니다. 다시 요청하세요.');
        }
        return this.draft;
    }
    private async testDraft(op:string,cases:string,epoch:number){
        const d=this.current(epoch);
        const revision=this.caseVersion;
        d.passed=undefined;
        this.state('원본과 변경안을 대조합니다.');
        await this.verify(d);
        const input={original:d.original,candidate:d.candidate,cases};
        const real=op==='isolated';
        const summary=real?'WSL2 격리 Python 검사':'제한된 정적 계산 · 실제 Python 실행 없음';
        const calc=await this.native.call({op:'examples',...input});
        const resultText=checkResult(calc);
        this.current(epoch);
        if(real && await win.showWarningMessage('기본 WSL2 배포판에서 함수 두 개를 격리 검사할까요?',
            {modal:true,detail:'검토한 함수와 입력 예시를 기본 배포판에 전달합니다. 격리가 실패하면 실행하지 않습니다.\n'+d.path},
            '격리 검사')!=='격리 검사'){this.state('격리 검사를 취소했습니다.');return;}
        this.current(epoch);
        const report=real?await this.native.isolated(input,()=>this.current(epoch)):calc;
        const results=real?checkResult(report):resultText;
        await this.verify(d);
        this.current(epoch);
        if(revision!==this.caseVersion)throw Error('입력 예시가 변경됐습니다. 다시 검사하세요.');
        if(report.passed&&calc.passed&&report.after.length===calc.after.length)
            d.passed=summary+' · '+report.after.length+'건 일치 · '+digest(cases);
        this.state(summary+' · 원본 → 변경안\n'+results+'\n'+(d.passed?'모든 예시가 일치합니다.':'미일치 또는 계산 불가 · 적용 차단'));
    }
    private async projectTests(epoch:number){
        const d=this.current(epoch);
        if(!d.passed)throw Error('입력 예시를 먼저 대조하세요.');
        const options=[{label:'unittest',description:'Python 표준 테스트'},
            {label:'pytest',description:'WSL2의 시스템 pytest 필요 · conftest와 프로젝트 설정 제외'}];
        const chosen=await win.showQuickPick(options,{title:'저장된 Python 프로젝트 검사 · 기본 WSL2',ignoreFocusOut:true});
        if(!chosen)return;
        this.current(epoch);
        await this.verify(d);
        const plan=await this.native.call({op:'projectTests',folder:d.folder,path:d.path,stamp:d.stamp});
        if(plan.stamp!==d.stamp||plan.files?.[plan.target]!==d.body||
           plan.target.toLowerCase()!==d.path.toLowerCase()||!plan.tests?.length)
            throw Error('검사할 프로젝트와 제안의 원본이 다릅니다.');
        const keys=Object.keys(plan.files).sort();
        const payload={kind:'project',runner:chosen.label,files:plan.files,target:plan.target,tests:plan.tests,after:d.after};
        if(Buffer.byteLength(JSON.stringify(payload))>4*1024*1024)throw Error('격리 검사 입력이 4 MiB를 초과합니다.');
        const dirty=()=>ws.textDocuments.some(doc=>doc.isDirty&&doc.uri.scheme==='file'&&
            relative(d.folder,doc.uri.fsPath)?.toLowerCase().endsWith('.py'));
        if(dirty())throw Error('프로젝트의 Python 문서를 먼저 저장하세요.');
        this.current(epoch);
        const list=JSON.stringify({runner:chosen.label,changed:plan.target,tests:plan.tests,python:keys},null,2);
        await win.showTextDocument(this.ui.preview('격리 검사 파일 목록.json',list),{preview:true});
        const yes='프로젝트 격리 검사';
        if(await win.showWarningMessage('기본 WSL2에서 프로젝트 테스트를 실행할까요?',{modal:true,detail:[
            d.folder,chosen.label+' · '+plan.tests.length+'개 테스트 파일 · Python 소스 '+keys.length+'개',
            '열린 파일 목록을 확인하세요. 저장된 원본과 제안 사본을 각각 격리해 실행합니다.',
            '테스트와 소스는 모델에 보내지 않습니다. 실패·생략·격리 오류가 있으면 적용을 차단합니다.',
            '원본 '+d.stamp,'변경 '+digest(d.after)].join('\n')},yes)!==yes){
            this.state('프로젝트 검사를 취소했습니다.');return;
        }
        this.current(epoch);
        d.project='';
        this.state('WSL2에서 원본과 변경안의 테스트를 각각 실행합니다.');
        await this.verify(d);
        this.current(epoch);
        if(dirty())throw Error('미저장 Python 문서가 있습니다. 다시 검사하세요.');
        const report=await this.native.isolated(payload,()=>this.current(epoch));
        const summary=projectSummary(report);
        await this.verify(d);
        this.current(epoch);
        if(dirty())throw Error('검사 중 문서가 바뀌었습니다. 다시 검사하세요.');
        if(report.passed)d.project=chosen.label+' · 프로젝트 '+report.total+'건 통과 · '+report.testDigest;
        this.state(chosen.label+' · 프로젝트 격리 검사\n'+summary+'\n'+(d.project?
            (d.passed?'변경안이 모든 테스트를 통과했습니다.':'입력 예시를 다시 확인하세요.'):'적용 차단 · 원인 확인 후 다시 검사하세요.'));
    }
    private async recover(remove:boolean,epoch:number){
        const secrets=this.ui.secrets;
        const doc=win.activeTextEditor?.document;
        const folder=this.ui.folder();
        const rel=doc&&doc.uri.scheme==='file'&&!doc.uri.authority&&relative(folder,doc.uri.fsPath);
        if(!secrets||!doc||!rel||!rel.toLowerCase().endsWith('.py'))
            throw Error('현재 프로젝트의 Python 파일을 열고 선택하세요.');
        const version=doc.version,body=doc.getText();
        const valid=()=>{
            if(epoch!==this.epoch||!ws.isTrusted||vs.env.remoteName||this.ui.folder()!==folder||
               doc.isClosed||doc.version!==version||doc.getText()!==body||relative(folder,doc.uri.fsPath)!==rel)
                throw Error('문서 또는 작업 폴더 상태가 달라졌습니다.');
        };
        valid();
        const key=recoveryKey(folder,rel),copy=await readCopy(secrets,key);
        if(!copy)throw Error('선택한 파일에 보관된 복원본이 없습니다.');
        valid();
        const confirmCopy=async()=>{
            const latest=await readCopy(secrets,key);
            if(!latest||latest.at!==copy.at||latest.before!==copy.before||latest.after!==copy.after)
                throw Error('다른 창에서 복원본이 변경되었습니다.');
            valid();
        };
        const details=[folder,rel,new Date(copy.at).toLocaleString(),'원본 '+copy.before,'변경 '+copy.after];
        if(remove){
            const yes='복원본 영구 삭제';
            if(await win.showWarningMessage('선택한 파일의 복원본을 삭제할까요?',{modal:true,
                detail:[...details,'프로젝트 파일은 그대로 둡니다.'].join('\n')},yes)!==yes)return;
            await confirmCopy();
            if(win.activeTextEditor?.document!==doc)throw Error('원본 편집기를 다시 선택하세요.');
            await secrets.delete(key);
            this.state('선택한 파일의 복원본을 삭제했습니다.');
            return;
        }
        const verify=async()=>{
            valid();
            if(doc.isDirty)throw Error('미저장 문서입니다. 저장 전 변경은 미저장 변경 되돌리기를 사용하세요.');
            const disk=await this.native.call({op:'recovery',folder,path:rel});
            valid();
            matchSaved(copy,disk,body);
            return disk.stamp;
        };
        const stamp=await verify();
        await this.ui.diff(rel+' · 저장 후 복원',body,copy.original);
        valid();
        const yes='원문을 버퍼에 복원';
        if(await win.showWarningMessage('Diff에서 확인한 원문을 복원할까요?',{modal:true,
            detail:[...details,'미저장 상태로 복원합니다. 확인 후 직접 저장하세요. 복원본은 별도로 삭제할 수 있습니다.'].join('\n')},yes)!==yes){
            this.state('저장 후 복원을 취소했습니다.');return;
        }
        valid();
        const editor=await win.showTextDocument(doc,{preview:false});
        await confirmCopy();
        if(stamp!==await verify())throw Error('검토 후 프로젝트가 변경됐습니다.');
        const info=await lstat(doc.uri.fsPath);
        valid();
        if(!info.isFile()||info.nlink!==1||!(info.mode&0o222)||doc.isDirty||!win.state.focused||
           win.activeTextEditor!==editor||editor.document!==doc||ws.getConfiguration('files',doc).get('autoSave')!=='off')
            throw Error('자동 저장을 끄고 문서와 편집기 상태를 확인하세요.');
        const range=new vs.Range(doc.positionAt(0),doc.positionAt(body.length));
        const ok=await editor.edit(builder=>builder.replace(range,copy.original),{undoStopBefore:true,undoStopAfter:true});
        if(this.undo?.doc===doc)this.undo=undefined;
        if(this.draft?.doc===doc)this.draft=undefined;
        if(!ok||doc.isClosed||!doc.isDirty||doc.getText()!==copy.original)throw Error('복원 결과를 확인하세요.');
        this.state('원문을 미저장 버퍼에 복원했습니다. 확인 후 직접 저장하세요.');
    }
    saved(doc:vs.TextDocument){
        if(this.undo?.doc===doc){this.undo=undefined;this.state('저장했습니다. 복원본을 보관했다면 저장 후 복원에서 원문을 확인하세요.');}
    }
    private async edit(restore:boolean,epoch:number,cases=''){
        const record=restore?this.undo:this.current(epoch);
        const proof=this.draft?.passed,project=this.draft?.project;
        if(!restore&&project==='')throw Error('프로젝트 격리 검사를 먼저 통과해야 합니다.');
        if(!record||!restore&&!proof?.endsWith(' · '+digest(cases)))throw Error('현재 입력의 검사 결과 또는 복원할 변경이 없습니다.');
        const {doc,body,after}=record;
        const changed=restore?after:undefined;
        const replacement=restore?body:after;
        await this.verify(record,changed);
        const editor=await win.showTextDocument(doc,{preview:false});
        const label=restore?'버퍼 복원':'버퍼에 적용';
        const backup='복원본 보관 후 적용',secrets=restore?undefined:this.ui.secrets;
        const decision=await win.showWarningMessage('QAgent · '+label,{modal:true,detail:[
            record.folder,record.path,'원본 '+digest(body),'변경 '+digest(after),restore?'':this.draft?.passed,
            ...(!restore&&project?[project]:[]),
            ...(secrets?['복원본 보관을 선택하면 파일 전체 원문을 현재 VS Code 프로필의 암호화 저장소에 보관합니다. 파일별 하나이며 직접 삭제할 때까지 유지합니다.']:[]),
            '미저장 상태로 반영합니다. 직접 저장하세요. 다른 확장 프로그램의 저장까지 막을 수는 없습니다.'].join('\n')},label,...(secrets?[backup]:[]));
        if(decision!==label&&!(secrets&&decision===backup))return;
        const valid=()=>{
            if(!restore){
                const draft=this.current(epoch);
                if(draft!==record||draft.passed!==proof||draft.project!==project)
                    throw Error('검사 결과가 만료되었습니다.');
                if(project&&ws.textDocuments.some(d=>d.isDirty&&d.uri.scheme==='file'&&relative(record.folder,d.uri.fsPath)?.toLowerCase().endsWith('.py')))
                    throw Error('미저장 Python 문서가 있습니다. 저장한 뒤 다시 검사하세요.');
            }
            if(this.epoch!==epoch||!win.state.focused||win.activeTextEditor!==editor||editor.document!==doc||
                doc.isClosed||ws.getConfiguration('files',doc).get('autoSave')!=='off')
                throw Error('자동 저장을 끄고 원본 편집기 상태를 확인하세요.');
            this.validateDocument(record,changed);
        };
        valid();
        const info=await lstat(doc.uri.fsPath);
        if(!info.isFile()||info.nlink!==1||!(info.mode&0o222))throw Error('읽기 전용 또는 링크 파일입니다.');
        await this.verify(record,changed);
        valid();
        if(secrets&&decision===backup){
            const disk=await this.native.call({op:'recovery',folder:record.folder,path:record.path});
            valid();
            if(disk.stamp!==record.stamp)throw Error('보관 전에 프로젝트가 바뀌었습니다.');
            const copy=newCopy(recoveryKey(record.folder,record.path),disk,body,after);
            await storeCopy(secrets,copy,valid);
            const latest=await this.native.call({op:'recovery',folder:record.folder,path:record.path});
            if(latest.raw!==copy.before||latest.stamp!==record.stamp)throw Error('복원본 보관 후 파일이 달라졌습니다.');
            valid();
        }
        const range=new vs.Range(doc.positionAt(0),doc.positionAt(doc.getText().length));
        const ok=await editor.edit(builder=>builder.replace(range,replacement),{undoStopBefore:true,undoStopAfter:true});
        this.draft=undefined;
        this.undo=undefined;
        if(!ok||doc.isClosed||doc.getText()!==replacement||!restore&&!doc.isDirty)
            throw Error('편집 결과가 다릅니다. 현재 문서를 확인하세요.');
        if(!restore)this.undo={...record,version:doc.version};
        this.state(restore?'원래 내용을 편집기에 복원했습니다.':decision===backup?
            '원문을 보관하고 버퍼에 적용했습니다. 직접 저장한 후에도 저장 후 복원을 사용할 수 있습니다.':
            '미저장 버퍼에 반영했습니다. 저장 전에는 여기서 되돌릴 수 있습니다.');
    }
    async action(op:string,text:string,cases:string){
        const epoch=this.epoch;
        if(op==='modelManage')return this.manage();
        if(op==='modelStart')return this.start();
        if(op==='modelAttach')return this.attach();
        if(op==='gpuDiagnose')return this.diagnose();
        if(op==='undoBuffer')return this.edit(true,epoch);
        if(op==='restoreSaved'||op==='deleteSaved')return this.recover(op==='deleteSaved',epoch);
        this.assertCurrent(epoch);
        if(!this.pipe||!this.endpoint)throw Error('로컬 모델을 먼저 시작하거나 연결하세요.');
        if(op==='reviewFiles'||op==='gitReview')return this.reviewSelection(op,text,epoch);
        if(Object.hasOwn(names,op))return this.ask(op,text,epoch);
        if(op==='proposalDiff'){
            const d=this.current(epoch);
            await this.verify(d);
            return this.ui.diff(d.path,d.body,d.after);
        }
        if(op==='projectTests')return this.projectTests(epoch);
        if(op==='applyBuffer')return this.edit(false,epoch,cases);
        if(op==='compareExamples'||op==='isolated')return this.testDraft(op,cases,epoch);
    }
    invalidateCases(){this.caseVersion++;if(this.draft)this.draft.passed=undefined;this.state();}
}
