import {lesson,lessons,hostGuide} from './tour';
import * as vs from 'vscode';
import {lstat, realpath, readFile, open} from 'node:fs/promises';
import {watchFile,unwatchFile,Stats} from 'node:fs';
import {posix} from 'node:path';
import {Bridge,Event,Proposal,Row,Snapshot,actions,allowed,hash,id,modes,patchDestination,relative,safePath,same,toWSL,userPermission,executionEnv} from './core';
import {History,archive} from './history';
import {html} from './view';
import {Library,Entry,configure,restored,store,recommended} from './profiles';
import {installation} from './install';
import {Transfer,preferences,validateFolder,samples} from './distribution';
import {documentInfo,bufferTarget} from './core';
import {PendingBuffer} from './buffer';

const ns='qagentLocal', win=vs.window, ws=vs.workspace;
const config=()=>ws.getConfiguration(ns);
const permission=()=>userPermission(config().inspect<boolean>('allowModelExecution'));
const permitted=()=>executionEnv(process.env,permission()).QAGENT_ALLOW_MODEL_EXECUTION==='1';
const titles:Record<string,string>={why:'구현 이유',ask:'질문',search:'코드 검색',callers:'호출 관계',review:'코드 리뷰',edit:'수정 제안',generate:'코드 생성',refactor:'리팩토링',testgen:'테스트 생성',plan:'수정 계획'};
const suggestions:Record<string,string>={review:'공개 계약과 실제 동작을 비교해 문제와 근거를 검토해줘.',testgen:'공개 계약과 문서를 기준으로 unittest 테스트를 생성해줘.',refactor:'호출 규약과 동작을 유지하고 읽기 쉽게 리팩토링해줘.'};
const severity:Record<string,vs.DiagnosticSeverity>={Critical:vs.DiagnosticSeverity.Error,Major:vs.DiagnosticSeverity.Warning,Minor:vs.DiagnosticSeverity.Information,Suggestion:vs.DiagnosticSeverity.Hint};

class Panel implements vs.WebviewViewProvider,vs.Disposable {
    private view?:vs.WebviewView;
    private installer=new Transfer();
    private managing=false;
    private async manage(action:string,key:string){
        if(!ws.isTrusted||process.platform!=='linux'||!samples.includes(key))return;
        if(this.installer.busy){
            if(action==='pause'||action==='cancel')this.installer.interrupt(action==='cancel');
            return;
        }
        if(this.managing)return;
        this.managing=true;
        const token=this.generation;
        const settings=this.ctx.workspaceState;
        const pref=preferences(settings.get('sample19'));
        const send=(data:Row)=>{if(this.generation===token)this.post({type:'assets',...data});};
        try{
            const builtin=this.builtin();
            const roots=[builtin,this.ctx.extensionPath,...(ws.workspaceFolders||[]).map(f=>f.uri.fsPath)];
            if(action==='choose')pref.key=key;
            if(action==='folder'){
                const pick=await win.showOpenDialog({title:'합성 파일을 저장할 개인 폴더',canSelectFiles:false,canSelectFolders:true,canSelectMany:false});
                if(!pick?.length||pick[0].scheme!=='file'||pick[0].authority)return;
                pref.folder=pick[0].fsPath;
            }
            if(action==='default')delete pref.folder;
            const base=pref.folder||this.ctx.globalStorageUri.fsPath;
            if(!pref.folder)await ws.fs.createDirectory(this.ctx.globalStorageUri);
            await validateFolder(base,roots);
            if(action==='remove'&&await win.showWarningMessage('선택한 연습용 파일과 중간본을 지울까요?',
                {modal:true,detail:'사용자 모델과 격리된 파일은 보존합니다.'},'연습 파일 제거')!=='연습 파일 제거')return;
            if(!ws.isTrusted||this.generation!==token)return;
            if(!['status','folder','default','choose'].includes(action)&&key!==pref.key)throw Error('선택이 변경됐습니다. 새로 고치세요.');
            if(['choose','folder','default'].includes(action)){
                await settings.update('sample19',pref); action='status';
            }
            if(this.generation!==token||!ws.isTrusted)return;
            const run=(cmd:string)=>this.installer.run(builtin,base,pref.key,cmd,send);
            send({event:'start',action,key:pref.key});
            try{
                const row=await run(action);
                send({...row,key:pref.key,action});
            }catch(e){
                if(action!=='status'&&this.generation===token){
                    const row=await run('status').catch(()=>undefined);
                    if(row)send({...row,key:pref.key});
                }
                throw e;
            }
        }catch(e){send({event:'error',message:e instanceof Error?e.message:'저장 폴더를 확인하세요.'});}
        finally{this.managing=false;}
    }

    private client?:Bridge;
    private folder?:vs.WorkspaceFolder;
    private history=new History(undefined,()=>false);
    private logs=win.createOutputChannel('QAgent');
    private diagnostics=vs.languages.createDiagnosticCollection(ns);
    private mode=''; private model:Row={}; private connected=false;
    private contextFiles=new Set<string>();
    private ignoreCurrent='';
    private changes=0;
    private edits=new Map<string,number>();
    private documentIds=new WeakMap<vs.TextDocument,string>();
    private canBuffer=false;
    private pending?:AbortController;
    private reviewed=new Map<string,string>();
    private health='';
    private installInfo?:Awaited<ReturnType<typeof installation>>;
    private active=''; private progress=''; private draft='';
    private proposals=new Map<string,{proposal:Proposal,docs:Snapshot,epoch:number}>();
    private observations=new Map<string,()=>void>();
    private diffs=new Map<string,Row>();
    private refs=new Map<string,Row>();
    private virtual=new Map<string,string>();
    private connecting?:Promise<void>;
    private generation=0;
    constructor(private ctx:vs.ExtensionContext){
        ctx.subscriptions.push(this.logs,this.diagnostics,ws.registerTextDocumentContentProvider('qagent-preview',{
            provideTextDocumentContent:uri=>this.virtual.get(uri.toString())??''
        }));
        const watcher=ws.createFileSystemWatcher('**/*');
        const changed=(uri:vs.Uri)=>{
            const name=this.path(uri);
            if(!name || (name.startsWith('.git/') && !/^\.git\/(HEAD$|index$|refs\/)/.test(name)))return;
            this.diagnostics.clear();
            this.expire();
        };
        // 탭을 닫아도 VS Code가 TextDocument 객체를 잠시 재사용할 수 있다.
        const closed=(uri:vs.Uri)=>{
            const path=this.path(uri);
            if(!path)return;
            this.edits.set(path,++this.changes);
            if(this.pending)this.cancelBuffer();
            changed(uri);
        };
        ctx.subscriptions.push(watcher,watcher.onDidChange(changed),watcher.onDidCreate(changed),watcher.onDidDelete(changed),
            ws.onDidChangeTextDocument(e=>{
                const p=this.path(e.document.uri);
                if(e.contentChanges.length && p){this.edits.set(p,++this.changes);changed(e.document.uri);this.header();}
            }),ws.onDidSaveTextDocument(d=>{changed(d.uri);this.header();}),
            ws.onDidCloseTextDocument(d=>{
                if(d.uri.scheme==='qagent-preview')this.virtual.delete(d.uri.toString());
                this.documentIds.delete(d);closed(d.uri);
            }),
            win.tabGroups.onDidChangeTabs(e=>{
                for(const tab of e.closed)if(tab.input instanceof vs.TabInputText)closed(tab.input.uri);
            }),
            win.onDidChangeActiveTextEditor(()=>this.header()),win.onDidChangeTextEditorSelection(()=>this.header()),
            ws.onDidChangeWorkspaceFolders(()=>{this.reset();this.folder=undefined;this.history=new History(undefined,()=>false);this.render();}),
            win.onDidChangeWindowState(e=>{if(!e.focused)this.cancelBuffer();}),
            ws.onDidChangeConfiguration(e=>{
                if(e.affectsConfiguration('files.autoSave'))this.cancelBuffer();
                if(e.affectsConfiguration(ns+'.engineRoot')||e.affectsConfiguration(ns+'.allowModelExecution')){
                    if(this.active)this.client?.cancel(this.active);
                    this.reset();
                }
            }));
    }
    resolveWebviewView(view:vs.WebviewView){
        this.view=view;
        view.webview.options={enableScripts:true,enableCommandUris:false,
            localResourceRoots:['dist','media'].map(p=>vs.Uri.joinPath(this.ctx.extensionUri,p))};
        view.webview.onDidReceiveMessage(m=>{
            if(view!==this.view||!allowed(m))return;
            void this.guard(async()=>{
                if(m.type==='ready'){this.render();if(ws.workspaceFolders?.length===1&&!this.needsEngine()&&!hostGuide(process.platform,vs.env.remoteName))await this.connect();return;}
                if(m.type==='asset')return this.manage(m.action,m.key);
                if(m.type==='command')return this.command(m.name);
                if(m.type==='remove'){
                    this.contextFiles.delete(m.path);
                    if(this.selection().path===m.path)this.ignoreCurrent=m.path;
                    this.header();return;
                }
                if(this.active)return;
                if(m.type==='location'&&this.refs.get(m.ref)?.example){
                    const {body,path,line}=this.refs.get(m.ref)!.example;
                    const doc=await ws.openTextDocument(this.preview(body,'예제/'+path));
                    await win.showTextDocument(doc,{preview:true,selection:doc.lineAt(line-1).range});return;
                }
                await this.connect();
                if(m.type==='diagnose'){
                    this.diskNotice();
                    const r=await this.request('diagnose',{run:m.run});
                    this.add({role:'agent',text:r.text});return;
                }
                if(m.type==='submit')return this.submit(m.mode,m.text);
                if(m.type==='action')return this.action(m.name,m.label,m.path);
                const info=this.refs.get(m.ref);
                if(!info)throw Error('근거 만료 · 다시 요청하세요.');
                if(m.type==='follow'&&info.follow)return this.followWhy(info,m.name);
                if(m.type==='whyReview'&&info.item?.proof)return this.why({finding:info.location,stamp:info.stamp,path:info.path});
                if(info.whyLink&&m.type==='location'){
                    const r=await this.request('whyLocate',{follow:info.whyLink,index:info.index});
                    const doc=await ws.openTextDocument(this.preview(r.body,r.link.version+'/'+r.link.path));
                    await win.showTextDocument(doc,{preview:true,selection:new vs.Range(doc.lineAt(r.link.line-1).range.start,doc.lineAt(r.link.end-1).range.end)});
                    return;
                }
                if(info.item)await this.location(info,m.type==='resolve');
            });
        },undefined,this.ctx.subscriptions);
        view.onDidDispose(()=>{if(this.view===view)this.view=undefined;});
        view.webview.html=html(view.webview,this.ctx.extensionUri);
    }
    private path(uri:vs.Uri){
        if(!this.folder || uri.scheme!=='file'||uri.authority!==this.folder.uri.authority)return;
        return relative(this.folder.uri.fsPath,uri.fsPath);
    }
    private uri(p:string){
        if(!safePath(p)||!this.folder)throw Error('프로젝트 경로가 아닙니다.');
        return vs.Uri.joinPath(this.folder.uri,p);
    }
    private selection():Row {
        const e=win.activeTextEditor;
        if(!e)return {};
        const path=this.path(e.document.uri);
        if(!path)return {};
        const s=e.selection;
        return {path,dirty:e.document.isDirty,line:s.active.line+1,range:s.isEmpty?undefined:
            [s.start.line+1,s.end.line+(s.end.character===0?0:1)]};
    }
    private snapshot():Snapshot {
        const result:Snapshot=new Map();
        for(const d of ws.textDocuments){
            const p=this.path(d.uri);
            if(!p)continue;
            if(!this.documentIds.has(d))this.documentIds.set(d,id());
            const body=d.offsetAt(new vs.Position(d.lineCount,0))>1024*1024?'':hash(d.getText());
            result.set(p,{uri:d.uri.toString(),version:d.version,dirty:d.isDirty,body,
                instance:this.documentIds.get(d)!,eol:d.eol===vs.EndOfLine.CRLF?'CRLF':'LF'});
        }
        return result;
    }
    private diskNotice(docs=this.snapshot()){
        const dirty=[...docs].filter(([,d])=>d.dirty);
        if(dirty.length)this.info('디스크 기준 · 미저장 문서 '+dirty.length+'개는 분석·실행 범위에서 제외합니다.');
    }
    private checkDocs(paths:string[],docs:Snapshot,epoch:number){
        if(paths.some(p=>(this.edits.get(p)??0)>epoch))throw Error('대상 문서가 변경되었습니다. 새 제안을 만드세요.');
        same(docs,this.snapshot(),paths);
    }
    private async memory(path:string,range?:number[]){
        const snap=this.snapshot().get(path);
        const d=ws.textDocuments.find(x=>this.path(x.uri)===path);
        if(!d||!snap?.dirty||!snap.body||Buffer.byteLength(d.getText())>32768)
            throw Error('미저장 Python 문서 한 개, 32 KiB 이하만 메모리 분석이 가능합니다.');
        const result=await this.request('memory',{files:[path],doc:documentInfo(snap),body:d.getText(),range});
        if(d.isClosed||!d.isDirty||d.version!==snap.version)throw Error('분석 중 버퍼 변경 · 다시 요청하세요.');
        return result;
    }
    private async verify(paths:string[],docs:Snapshot,epoch:number,hashes?:Row[]){
        this.checkDocs(paths,docs,epoch);
        for(const path of paths){
            const file=this.uri(path);
            if(docs.has(path)){
                if(await realpath(file.fsPath)!==file.fsPath)throw Error('링크 경로 차단');
                const stat=await lstat(file.fsPath);
                if(!docs.get(path)?.body||!stat.isFile()||stat.size>1024*1024)
                    throw Error('일반 파일 1 MiB까지만 지원합니다.');
                const raw=await readFile(file.fsPath);
                if(hash(raw.toString('utf8').replace(/^\uFEFF/,''))!==docs.get(path)?.body)
                    throw Error('편집기와 디스크 불일치 · '+path);
                const entry=hashes?.find(x=>x.path===path);
                if(entry && hash(raw)!==entry.before)throw Error('기준 해시 변경 · '+path);
            }
        }
        this.checkDocs(paths,docs,epoch);
    }
    private post(m:Row){void this.view?.webview.postMessage(m);}
    // Windows에서 바뀐 파일은 WSL의 파일 이벤트로 전달되지 않을 수 있다.
    // 현재 결과가 가리키는 파일의 메타데이터만 제한적으로 재확인한다.
    private observe(path:string){
        if(!this.canBuffer || this.observations.has(path)||this.observations.size>=24)return;
        const file=this.uri(path).fsPath;
        const update=(now:Stats,old:Stats)=>{
            if(this.observations.get(path)!==release||
                (now.size===old.size&&now.ino===old.ino&&now.ctimeMs===old.ctimeMs&&now.mtimeMs===old.mtimeMs))return;
            this.edits.set(path,++this.changes);
            this.diagnostics.clear();this.expire();
            this.info('디스크 변경 감지 · '+path+' · 편집기와 원본을 대조하고 다시 검토하세요.');
        };
        const release=()=>unwatchFile(file,update);
        watchFile(file,{interval:1500,persistent:false},update);
        this.observations.set(path,release);
    }
    private stopObserving(){
        for(const release of this.observations.values())release();
        this.observations.clear();
    }
    private expire(){
        this.stopObserving();
        this.refs.clear();this.diffs.clear();
        for(const m of this.history.current.messages){
            if(m.role==='proposal')m.tested='재검토 필요';
            if(m.role==='tests'||m.role==='why')m.expired=true;
            for(const link of m.links||[])link.enabled=false;
        }
        this.post({type:'stale'});
    }
    private header(){
        const current=this.selection();
        if(current.path!==this.ignoreCurrent)this.ignoreCurrent='';
        const locked=executionEnv(process.env,true).QAGENT_ALLOW_MODEL_EXECUTION!=='1';
        const permissionState=locked?'환경 잠금':!ws.isTrusted?'신뢰 필요':permitted()?'허용 · 전송은 건별 승인':'차단';
        this.post({type:'header',permissionState,guide:hostGuide(process.platform,vs.env.remoteName),introduced:!!this.ctx.workspaceState.get('introduced19'),
            savedModel:this.client&&this.connected?restored(this.library())?.label:undefined,health:this.health+'\n공급자 · '+(this.model.provider||this.model.engine||'확인 보류'),setup:this.needsEngine(),project:this.folder?.name??ws.workspaceFolders?.[0]?.name,model:this.model,mode:this.mode,connected:this.connected,
            files:[...this.contextFiles],current:this.ignoreCurrent?{}:current,busy:!!this.active,progress:this.progress,
            canBuffer:this.canBuffer,host:vs.env.remoteName==='wsl'?'Remote WSL':'Linux'});
    }
    private render(){
        this.post({type:'thread',messages:this.history.current.messages,draft:this.draft});
        this.header();
    }
    private add(m:Row){
        const chat=this.history.current;
        if(m.role==='user'&&!m.volatile&&chat.name==='새 대화')chat.name=m.text.slice(0,44);
        chat.messages.push(m);
        if(chat.messages.length>150)chat.messages.shift();
        this.post({type:'append',message:m});
        if(m.role==='agent'||m.role==='user')this.history.save();
    }
    private info(text:string){this.add({role:'note',text});}
    private stopSession(){
        this.installer.interrupt();
        this.stopObserving();this.cancelBuffer();this.canBuffer=false;this.reviewed.clear();this.edits.clear();
        const client=this.client;
        this.generation++;this.client=undefined;this.connected=false;this.connecting=undefined;
        client?.dispose();
    }
    private reset(){
        this.stopSession();
        this.proposals.clear();this.refs.clear();this.diffs.clear();this.diagnostics.clear();this.contextFiles.clear();this.virtual.clear();
        this.mode='';this.active='';this.progress='';this.draft='';this.model={};this.ignoreCurrent='';
        this.history.current.messages=archive([this.history.current])[0].messages;
        this.render();
    }
    dispose(){
        // The extension host may have already disposed the diagnostics and Webview.
        this.view=undefined;
        this.stopSession();
    }
    async guard(fn:()=>Promise<unknown>){
        try{await fn();}catch(e){
            const text=e instanceof Error?e.message:'요청 오류';
            if(text==='세션 종료')return;
            if(text.startsWith('사용자 취소')){this.info(text);return;}
            this.add({role:'error',text});
            if(!this.view?.visible)void win.showErrorMessage('QAgent · '+text);
        }
    }
    private async connect(){
        if(this.connected)return;
        if(!this.connecting)this.connecting=this.start(this.generation).finally(()=>{this.connecting=undefined;});
        await this.connecting;
    }
    private async start(epoch:number){
        if(!ws.isTrusted)throw Error('신뢰한 작업 공간에서만 사용할 수 있습니다.');
        if(process.platform!=='linux'||(vs.env.remoteName && vs.env.remoteName!=='wsl'))
            throw Error('Windows에서는 WSL 확장으로 폴더를 WSL에서 다시 여세요. Linux 작업 공간 호스트가 필요합니다.');
        const roots=ws.workspaceFolders;
        if(roots?.length!==1||roots[0].uri.scheme!=='file')throw Error('프로젝트 루트 폴더 하나를 여세요.');
        const folder=roots[0],root=folder.uri.fsPath;
        const source=this.enginePath();
        if(source===root||source.startsWith(root+'/'))throw Error('작업 폴더 안의 엔진을 실행할 수 없습니다.');
        this.installInfo=await installation(source,source===this.builtin());
        const {engine}=this.installInfo;
        if(await realpath(root)!==root)
            throw Error('실제 프로젝트 루트와 QAgent 실행 파일 경로를 확인하세요.');
        if(this.generation!==epoch)throw Error('세션 종료');
        if(!this.folder || this.folder.uri.toString()!==folder.uri.toString()){
            const uri=this.ctx.storageUri && vs.Uri.joinPath(this.ctx.storageUri,'chat-'+hash(root)+'.json');
            this.history=new History(uri,()=>config().inspect<boolean>('saveHistory')?.globalValue===true);
            await this.history.load();
            this.folder=folder;
        }
        if(this.generation!==epoch)throw Error('세션 종료');
        this.client?.dispose();
        const b=this.client=new Bridge(engine,root,()=>{if(this.client===b){this.reset();}},this.installInfo.builtin,permission());
        const result=await this.request('open');
        if(this.client!==b)throw Error('세션 종료');
        this.mode=result.mode;this.canBuffer=result.buffer===true;
        this.logs.appendLine('색인 완료 · '+result.files+'개 · '+result.mode);
        this.model=await this.request('model');
        const status=await this.request('environment');
        if(status.version!==this.ctx.extension.packageJSON.version||status.engine!==engine||status.data.startsWith(engine+'/'))throw Error('엔진 경로 또는 버전 불일치');
        const previous=this.ctx.workspaceState.get('trustedEngine')||config().inspect<string>('engineRoot')?.globalValue;
        const migration=previous&&!this.ctx.workspaceState.get('engine15')?'\n이전 경로 보존 · 외부 엔진 재선택 필요':'';
        this.health=[vs.env.remoteName==='wsl'?'Linux · Remote WSL':'Linux · 로컬 호스트',
            '단일 프로젝트 · 신뢰 확인', (this.installInfo.builtin?'내장 · 무결성 확인':'사용자 지정')+' · '+status.version,
            'Python '+status.python+' · Git '+(status.git?'사용 가능':'미설치 · 변경 분석 제한'),
            '격리 검사 · '+(status.isolated?'사용 가능':'미지원 · 검색과 설명 가능'),
            '사용자 데이터 · '+status.data,'GPU · 확인 보류',engine+migration].join('\n');
        const saved=restored(this.library());
        let restoreError=false;
        if(saved&&!this.model.fixture){
            try{this.model=await this.request('provider',saved.profile);}
            catch{restoreError=true;}
        }
        if(this.client!==b)return;
        this.connected=true;
        this.render();
        if(restoreError)this.info('프로필 복원 실패 · 모델 없이 시작합니다. 공급자 설정을 확인하세요.');
        if(result.partial)this.info('색인 일부 누락 · 전체 프로젝트로 해석하지 마세요.');
        if(this.mode==='ext4'){
            const {text}=await this.request('pending');
            if(text && !text.includes('작업 · 없음'))this.info(text);
        }
    }
    private async request(op:string,params:Row={},approve?:(e:Event,b:Bridge)=>Promise<void>,
                          commit?:(r:Row)=>Promise<string>){
        const b=this.client;
        if(!b||!ws.isTrusted)throw Error('연결을 확인하세요.');
        if(this.active)throw Error('현재 작업이 끝나거나 중단된 뒤 다시 시도하세요.');
        const start=Math.round(performance.now());
        let failure:unknown;
        const handle=b.call(op,params,e=>{
            if(this.client!==b)return;
            switch(e.event){
                case 'installProgress':this.post({...e,type:'installProgress'});return;
                case 'delta':this.draft+=e.text;this.post({type:'delta',text:e.text});return;
                case 'localApproval':
                    this.progress='로컬 작업 승인 대기 중';
                    void this.localConsent(e,b,params).catch(err=>{failure=err;b.cancel(e.request);});break;
                case 'transfer':
                    this.progress='외부 전송 동의 대기 중';
                    void this.transfer(e,b).catch(err=>{failure=err;b.cancel(e.request);});break;
                case 'approval':
                    if(!approve){b.cancel(e.request);return;}
                    this.progress='전체 작업 승인 대기 중';
                    void approve(e,b).catch(err=>{failure=err;b.cancel(e.request);});break;
                case 'phase': case 'tool':case 'test':this.progress=e.text;break;
                case 'files':this.progress=(e.batch?'검토 '+e.batch+'/'+e.count+' · ':'')+e.paths.slice(0,4).join(', ');break;
                case 'usage':this.logs.appendLine('추론 '+JSON.stringify(e.stats));return;
                default:return;
            }
            this.header();
        });
        this.active=handle.request;this.progress='요청 전송 중';this.header();
        try{
            const result=await handle.promise;
            if(this.client!==b)throw Error('세션 종료');
            if(commit)return {text:await commit(result)};
            return result;
        }catch(err){throw failure||err;}
        finally{
            this.logs.appendLine(op+' '+(Math.round(performance.now())-start)+' ms');
            if(this.active===handle.request){this.active='';this.progress='';this.draft='';this.post({type:'end'});this.header();}
        }
    }
    private async choose(multi=true):Promise<string[]>{
        const {files}=await this.request('files');
        const picked=await win.showQuickPick(files as string[],{canPickMany:multi,title:'프로젝트 파일 선택 · 최대 10개'});
        return picked?Array.isArray(picked)?picked:[picked]:[];
    }
    private async currentWhy(text:string,name='why'){
        const diff=this.diffs.get(win.activeTextEditor?.document.uri.toString()||'');
        if(diff)return this.why({...diff,text});
        const s=this.selection();
        if(!s.path||name==='whyDiff')throw Error('저장한 파일 또는 해당 버전의 Diff를 먼저 여세요.');
        return this.why({path:s.path,text,...(name==='whyFile'?{}:s.range?{range:s.range}:{cursor:s.line})});
    }
    private async followWhy(info:Row,name:string){
        const input:Row={follow:info.follow};
        if(name==='question'){
            input.text=await win.showInputBox({title:'같은 버전에 추가 질문 · 정적 분석',prompt:'복잡도, 영향, 테스트, 호출, 대안'});
            if(!input.text)return;
            input.focus='why';
        }else if(name==='level'){
            const levels:Row={'짧은 설명':'brief','입문자':'beginner','일반 개발자':'developer','심화':'advanced','기술 면접 준비':'interview'};
            const label=await win.showQuickPick(Object.keys(levels),{title:'설명 수준'});
            if(!label)return;
            input.level=levels[label];input.focus='why';
        }else if(name==='detail'){
            if(this.modelGuide())return;
            if(await win.showInformationMessage('선택한 모델에 상세 설명을 요청할까요?',{modal:true},'요청')!=='요청')return;
            input.detail=true;
        }else if(name==='next'||name==='previous'){
            return this.why({...info.source,hunk:info.hunk+(name==='next'?1:-1),expected:info.stamp});
        }else if(name==='quiz')input.quiz=true;
        else {input.focus=name;if(name==='easy')input.level='beginner';}
        return this.why(input,info.source);
    }
    private async why(params:Row,source:Row=params){
        if(this.snapshot().get(source.path)?.dirty)throw Error('설명 대상에 미저장 변경이 있습니다. 저장한 뒤 다시 요청하세요.');
        this.diskNotice();
        const epoch=this.changes;
        const result=await this.request('why',params);
        if(epoch!==this.changes)throw Error('설명 중 변경 · 다시 요청하세요.');
        const ref=id();
        this.refs.set(ref,{follow:result.follow,source,hunk:result.target.hunk,stamp:result.target.stamp});
        const links=result.links.map((link:Row,index:number)=>{
            const key=id();
            if(!safePath(link.path))throw Error('근거 경로 오류');
            this.refs.set(key,{whyLink:result.follow,index});
            if(link.version==='WORKTREE')this.observe(link.path);
            return {ref:key,label:link.path+':'+link.line+' · '+link.version,enabled:true};
        });
        this.add({role:'why',data:result,ref,links,volatile:true});
    }
    private async submit(kind:string,text:string,override?:Row){
        if(!modes.includes(kind))return;
        if(!['why','plan','search','callers'].includes(kind)&&this.modelGuide())return;
        const s=this.selection();
        if(kind==='why'){this.add({role:'user',text,title:titles.why,volatile:true});return this.currentWhy(text);}
        const files=[...this.contextFiles];
        if(s.path && s.path!==this.ignoreCurrent && !files.includes(s.path))files.unshift(s.path);
        if(!override && s.range && files.length>1)throw Error('선택 영역은 파일 한 개에만 사용합니다. 문맥을 정리하거나 선택을 해제하세요.');
        const args:Row={text,...(override??{files,range:files.includes(s.path)?s.range:undefined})};
        const docs=this.snapshot(),epoch=this.changes;
        const targets:string[]=args.files||[];
        const dirty=targets.filter(p=>docs.get(p)?.dirty);
        if(dirty.length&&['ask','review'].includes(kind)){
            if(targets.length!==1)throw Error('미저장 버퍼 분석은 한 파일씩 진행하세요. 나머지 문맥을 제거하세요.');
            const result=await this.memory(dirty[0],args.range);
            this.add({role:'user',text,title:titles[kind],scope:dirty[0],volatile:true});
            this.add({role:'agent',text:result.text,volatile:true,partial:true});return;
        }
        this.diskNotice(docs);
        if(!['search','callers'].includes(kind))await this.verify(targets,docs,epoch);
        this.add({role:'user',text,title:titles[kind],scope:args.git||args.files?.join(', ')});
        const op=['edit','generate','refactor','testgen'].includes(kind)?'propose':kind;
        const result=await this.request(op,kind==='plan'?args:{...args,action:kind});
        if(result.grounding)this.info(result.grounding.status+' · 의미 미검증'+
            (result.grounding.references.length?' · 참고 파일 '+result.grounding.references.join(', '):''));
        if(result.proposal)this.record(result.proposal,docs,epoch);
        else {
            const links:Row[]=[];
            if(op==='review')this.diagnostics.clear();
            for(const item of [...(result.links||[]),...(result.findings||[])]){
                const proof=item.proof??item;
                if(!safePath(proof.path)||!proof.line)continue;
                const ref=id();
                const loc={...proof,stamp:result.stamp,item};
                if(epoch===this.changes && (item.proof||proof.version==='WORKTREE')){
                    this.refs.set(ref,loc);
                    if(proof.version==='WORKTREE')this.observe(proof.path);
                    if(item.proof && item.judgment==='verified' && item.current && !docs.get(proof.path)?.dirty)this.diagnose(item);
                }
                links.push({ref,label:proof.path+':'+proof.line+' · '+(proof.excerpt||proof.version),enabled:this.refs.has(ref),
                            finding:item.proof?item:undefined});
            }
            this.add({role:'agent',text:result.text,links,origin:
                ['search','callers','plan'].includes(kind)?'내장 분석':this.model.fixture||['mock','fixture'].includes(this.model.provider)?'시뮬레이션':
                result.model?'AI 응답':'출처 미확인',partial:result.complete===false,model:result.model,tokens:result.tokens});
        }
    }
    private diagnose(item:Row){
        const uri=this.uri(item.proof.path),n=item.proof.line-1;
        const row=new vs.Diagnostic(new vs.Range(n,0,n,Math.max(1,item.code.length)),
            item.summary+' · '+item.verification,severity[item.severity]);
        row.source='QAgent';row.code=item.severity;
        this.diagnostics.set(uri,[...(this.diagnostics.get(uri)||[]),row]);
    }
    private async location(info:Row,fix:boolean){
        const {path,line}=info;
        if(this.snapshot().get(path)?.dirty&&info.version==='WORKTREE')throw Error('미저장 버퍼와 다른 디스크 위치입니다.');
        const r=await this.request('locate',{files:[path],line,stamp:info.stamp,version:info.version});
        if(r.body!==undefined){
            const snapshot=await ws.openTextDocument(this.preview(r.body,info.version+'/'+path));
            if(line>snapshot.lineCount||snapshot.lineAt(line-1).text.trim()!==info.item.code.trim())throw Error('Git 원문 변경');
            await win.showTextDocument(snapshot,{selection:snapshot.lineAt(line-1).range,preview:true});
            return;
        }
        if(await realpath(this.uri(path).fsPath)!==this.uri(path).fsPath)throw Error('링크 차단');
        if(fix){
            if(info.version!=='WORKTREE')throw Error('현재 작업 트리에서 다시 리뷰하세요.');
            const text=await win.showInputBox({title:'검토 후보를 확인하고 수정 요청 작성',value:'해당 문제를 수정해줘',prompt:info.item.summary+' · '+info.item.fix});
            if(text){
                const syms=(await this.request('select',{files:[path]})).symbols as Row[];
                const fn=syms.filter(r=>r.start<=line && line<=r.end).sort((a,b)=>(a.end-a.start)-(b.end-b.start))[0];
                await this.submit('edit',text,{files:[path],finding:info.location,range:fn?[fn.start,fn.end]:[line,line]});
            }
            return;
        }
        const doc=await ws.openTextDocument(this.uri(path));
        if(doc.isDirty||line>doc.lineCount)throw Error('문서 변경 · 다시 리뷰하세요.');
        await win.showTextDocument(doc,{selection:doc.lineAt(line-1).range,preview:true});
    }
    private record(proposal:Proposal,docs:Snapshot,epoch:number,tested?:string){
        this.checkDocs(proposal.files.map(f=>f.path),docs,epoch);
        this.proposals.set(proposal.label,{proposal,docs,epoch});
        for(const file of proposal.files)if(file.before)this.observe(file.path);
        const f=proposal.files[0];
        const buffer=!!(this.canBuffer&&proposal.files.length===1&&f?.before&&f.path.endsWith('.py')&&docs.has(f.path));
        this.add({role:'proposal',proposal,mode:this.mode,tested,buffer});
    }
    private preview(body:string,title:string){
        const uri=vs.Uri.from({scheme:'qagent-preview',path:'/'+id()+'/'+title});
        this.virtual.set(uri.toString(),body);
        return uri;
    }
    private async authorize(e:Event,b:Bridge,docs:Snapshot,epoch:number,label?:string){
        const binding=e.binding;
        const paths=binding.files.map((x:Row)=>x.path);
        if(label && label!==binding.proposal)throw Error('제안 버전 불일치');
        const details=binding.kind==='apply'?'전체 적용':binding.kind==='undo'?'되돌리기':'복구';
        const ensure=async()=>{
            if(this.client!==b||!ws.isTrusted||this.active!==e.request||!this.folder||
               ws.workspaceFolders?.[0].uri.toString()!==this.folder.uri.toString())throw Error('승인 대상 만료');
            await this.verify(paths,docs,epoch,details==='복구'?undefined:binding.files);
        };
        await ensure();
        const uri=this.preview(e.diff,binding.operation+'.diff');
        await win.showTextDocument(await ws.openTextDocument(uri),{preview:true,preserveFocus:true});
        const detail=[b.root,binding.operation+' · '+binding.proposal,paths.join('\n'),e.summary,
            '전체 변경은 열린 Diff에서 확인하세요. 120초 뒤 만료됩니다.'].join('\n\n');
        const answer=await win.showWarningMessage('QAgent · '+paths.length+'개 파일 '+details,{modal:true,detail},'검토로 돌아가기',details);
        if(answer!==details){b.cancel(e.request);return;}
        await ensure();
        b.approve(e);
    }
    private cancelBuffer(){
        if(!this.pending)return;
        this.pending.abort();
        this.client?.cancel(this.active);
    }
    private async buffer(v:Proposal,docs:Snapshot,epoch:number){
        if(!this.canBuffer||this.pending||!this.client)throw Error('이 위치에는 버퍼 적용을 지원하지 않습니다.');
        const conn=this.client,target=v.files[0];
        const reviewed=this.reviewed.get(v.label);
        const version=bufferTarget(v,docs,'off',!!reviewed);
        const doc=ws.textDocuments.find(d=>!d.isClosed&&d.uri.toString()===version.uri);
        if(!doc)throw Error('열었던 문서가 닫혔습니다. 새 제안을 만드세요.');
        const abort=this.pending=new AbortController();
        const change=new PendingBuffer(v,docs,doc,reviewed!,()=>{
            if(this.client!==conn||abort.signal.aborted||!ws.isTrusted||ws.workspaceFolders?.length!==1||
               ws.workspaceFolders[0].uri.toString()!==this.folder?.uri.toString()||
               this.proposals.get(v.label)?.proposal!==v)throw Error('버퍼 승인 만료');
            this.checkDocs([target.path],docs,epoch);
        });
        try{
            const snapshot=await change.focus();
            const result=await this.request('buffer',{id:v.id,version:v.version,doc:snapshot},async(e,b)=>{
                if(b!==conn||!(await change.approve(e,b.root)))return b.cancel(e.request);
                change.validate();
                b.approve(e);
            },r=>change.commit(r));
            this.reviewed.delete(v.label);
            this.info(result.text);
        }finally{if(this.pending===abort)this.pending=undefined;}
    }
    private async action(name:string,label?:string,path?:string){
        if(!label){
            const options=[...this.proposals.keys()].reverse();
            if(name==='test')options.push('원본 기준선');
            label=await win.showQuickPick(options,{title:'대상 선택'});
            if(!label)return;
        }
        const entry=this.proposals.get(label);
        const v=entry?.proposal;
        if(!v && !(name==='test'&&label==='원본 기준선'))throw Error('현재 세션에서 제안을 다시 생성하세요.');
        const params=v?{id:v.id,version:v.version}:{};
        if(v&&name==='whyProposal')return this.why({...params,path});
        if(v&&(name==='diff'||name==='previous')){
            const p=path||await win.showQuickPick(v.files.map(x=>x.path),{title:label+' · 파일별 변경'});
            if(!p||!v.files.some(x=>x.path===p))return;
            const prev=name==='previous';
            const r=await this.request('diff',{...params,path:p,previous:prev});
            const base=prev?'v'+(v.version-1):'WORKTREE';
            const left=this.preview(r.before,p),right=this.preview(r.after,p);
            for(const uri of [left,right])this.diffs.set(uri.toString(),{...params,path:p,previous:prev});
            await vs.commands.executeCommand('vscode.diff',left,right,
                p+' · '+base+' ↔ '+label,{preview:true});
            if(!prev&&v.files.length===1&&this.proposals.get(label)===entry)this.reviewed.set(label,hash(r.after));
            return;
        }
        if(name==='reject'){
            await this.request('reject',params);this.proposals.delete(label);this.info(label+' 거절됨');return;
        }
        const docs=entry?.docs??this.snapshot(), epoch=entry?.epoch??this.changes;
        const paths=v?.files.map(x=>x.path)??[];
        await this.verify(paths,docs,epoch,v?.files);
        if(name==='buffer'&&v)return this.buffer(v,docs,epoch);
        if(name==='test'||name==='fix')this.diskNotice();
        if(name==='patch'){
            const b=this.client!;
            const uri=await win.showSaveDialog({title:'검사한 패치를 프로젝트 밖에 새 파일로 저장',
                filters:{'Git Patch':['patch']},saveLabel:'내보내기'});
            if(!uri)return;
            const dir=await realpath(posix.dirname(uri.fsPath));
            if(b!==this.client||uri.scheme!=='file'||uri.authority||dir!==posix.dirname(uri.fsPath)||
                !patchDestination(b.root,uri.fsPath))throw Error('프로젝트 외부의 실제 경로와 .patch 확장자가 필요합니다.');
            const r=await this.request('patch',params);
            await this.verify(paths,docs,epoch,v?.files);
            if(hash(r.patch)!==r.sha256||this.client!==b)throw Error('패치 무결성 확인 실패');
            const f=await open(uri.fsPath,'wx',0o600);
            try{await f.writeFile(r.patch);await f.sync();}finally{await f.close();}
            this.info(r.message+'\n'+uri.fsPath+'\nSHA-256 '+r.sha256);
            return;
        }
        const result=await this.request(name,{...params,attempts:config().get('attempts')},
           name==='apply'?(e,b)=>this.authorize(e,b,docs,epoch,label):undefined);
        if(result.results){
            const target=result.proposal?.label;
            this.add({role:'tests',data:result});
            if(target){
                const final=result.results.supplement?.status??result.results.final?.status;
                const status=final==='성공'&&!result.verified?'검증 미완료':final||result.reason;
                if(result.proposal.label!==label)this.record(result.proposal,docs,epoch,status);
                const last=this.history.current.messages.find(m=>m.proposal?.label===target);
                if(last)last.tested=status;
                this.post({type:'tested',label:target,status});
            }
        }
        if(!result.results && result.proposal && result.proposal.label!==label)this.record(result.proposal,docs,epoch);
        if(result.text||result.message)this.info(result.text||result.message);
    }
    private secretName(){
        return 'qagent.provider.'+hash(JSON.stringify([this.client?.project,this.model.endpoint,this.model.model]));
    }
    private async transfer(e:Event,b:Bridge){
        const x=e.binding;
        if(this.client!==b||this.model.execution_allowed!==true||!ws.isTrusted||!permitted()||this.model.fixture||x.simulated||
            !this.model.endpoint||x.target!==this.model.endpoint||x.model!==this.model.model||
            hash(e.preview)!==x.digest)throw Error('전송 대상 확인 실패');
        const preview=this.preview(e.preview,'transfer.json');
        try{
            await win.showTextDocument(await ws.openTextDocument(preview),{preview:true});
            const result=await win.showWarningMessage('코드와 대화가 지정한 서비스로 전송됩니다.',
                {modal:true,detail:[x.target,x.model,...(e.budget?['파일 '+e.budget.files.join(', '),
                    '예상 입력 '+e.budget.cost+' '+e.budget.unit+' / 문맥 '+e.budget.context,
                    '출력 설정 '+e.budget.configured+' / 실제 '+e.budget.actual+' · 전체 '+e.budget.timeout+'초']:[]),'열린 전송 본문 전체를 검토하세요. 이번 한 건에만 동의합니다.',x.digest].join('\n')},
                '거절','한 번 전송');
            if(result!=='한 번 전송'||this.client!==b||this.active!==e.request||!ws.isTrusted||!permitted())return b.cancel(e.request);
            const key=this.model.managed?'':await this.ctx.secrets.get(this.secretName());
            if(this.client===b&&this.active===e.request&&ws.isTrusted&&permitted())b.consent(e,key||'');
            else b.cancel(e.request);
        }finally{this.virtual.delete(preview.toString());}
    }
    private modelGuide(){
        if(this.model.fixture||this.model.ready||this.model.can_request)return false;
        this.add({role:'guide',text:this.model.managed?'서버 관리에서 프로필과 파일을 확인하고 서버를 시작하세요.':
            '모델이 필요합니다. 모델 관리에서 내 컴퓨터 또는 기존 서버를 선택하세요. 검색, 호출 관계와 구현 이유는 지금 사용할 수 있습니다.'});
        return true;
    }
    private tourGranted=false;
    private touring=false;
    private async showLesson(step:string){
        if(this.active||this.touring||!ws.isTrusted)return;
        const problem=hostGuide(process.platform,vs.env.remoteName);
        if(problem)throw Error(problem);
        if(!this.view?.visible)await vs.commands.executeCommand(ns+'.chat.focus');
        this.touring=true;
        try{
            if(!this.tourGranted){
                const consent=await win.showInformationMessage('예제 프로젝트를 열까요?',{modal:true,
                    detail:'내장 예제를 임시 폴더에서 분석하고 읽기 전용으로 표시합니다. 단계마다 임시 사본을 지웁니다. 내 프로젝트는 변경하지 않으며 모델과 네트워크를 사용하지 않습니다.'},'예제 열기');
                if(consent!=='예제 열기'||!ws.isTrusted)return;
                this.tourGranted=true;
            }
            const r=await lesson(this.builtin(),step);
            if(!ws.isTrusted)return;
            const links:Row[]=[],seen=new Set<string>();
            for(const l of r.links){
                if(seen.has(l.path))continue;
                seen.add(l.path);
                const ref=id();
                this.refs.set(ref,{example:{body:r.bodies[l.path],path:l.path,line:l.line}});
                links.push({ref,label:l.path+':'+l.line,enabled:true});
            }
            if(step==='sampleChange'){
                await vs.commands.executeCommand('vscode.diff',this.preview(r.original,'원래/ledger.py'),
                    this.preview(r.bodies['ledger.py'],'변경/ledger.py'),'예제 · 중복 처리 전후');
            }else{
                const doc=await ws.openTextDocument(this.preview(r.bodies[r.path],'예제/'+r.path));
                await win.showTextDocument(doc,{preview:true,preserveFocus:true});
            }
            this.add({role:'tour',volatile:true,step,text:r.text,items:r.items,links});
        }finally{this.touring=false;}
    }
    private requireLocal(){
        if(!permitted()||!ws.isTrusted||this.model.fixture)
            throw Error('이 창에서는 실행이 차단됐습니다. 환경 잠금을 확인하고 명령 팔레트에서 QAgent: 모델 실행 허용을 선택하세요.');
        if(!this.installInfo?.builtin)throw Error('로컬 설정과 설치는 내장 엔진으로 재설정한 뒤 사용하세요.');
    }
    private async localConsent(e:Event,b:Bridge,params:Row){
        this.requireLocal();
        const probe=params.action==='connectionTest';
        const runtime=params.action==='runtimeInstall';
        const server=e.binding.op==='localAction'&&!probe;
        const cfg=params.config;
        const text=probe?'로컬 연결 검사':runtime?'실행 환경 설치':server?(params.action==='restart'?'관리 서버 재시작':'관리 서버 시작'):
            ({install:'다운로드',resume:'다운로드 재개',retry:'격리 후 재시도',remove:'관리 모델 제거',cancel:'미완료 전송 삭제'} as Row)[params.action];
        if(!text||e.binding.op!==((server||probe)?'localAction':'catalogAction'))throw Error('승인할 수 없는 요청');
        const detail=probe?[params.endpoint,params.model,'같은 로컬 서버의 /v1/models에 모델 목록을 요청합니다. 코드와 인증 정보는 보내지 않습니다.']:
            runtime?['ggml-org/llama.cpp b13435 · Ubuntu x64 CUDA 12.8 · MIT','GitHub 공식 배포처 및 GitHub CDN · 1 GiB 여유 필요',
                'SHA-256 1d675766960981da835b23a5ef0031a2d86992b3782572a0123f34157f18ac52',params.base,
                '검증 후 전용 폴더에 설치합니다. 손상된 관리본은 격리합니다. 드라이버는 설치하지 않습니다. 실행은 별도 승인합니다.']:
            server?[cfg.binary.path,cfg.binary.version+' · '+cfg.binary.sha256,
            '실행 파일과 같은 폴더의 라이브러리도 신뢰할 수 있어야 합니다.',cfg.gguf.path,
            ...[cfg.gguf,...(cfg.gguf.shards||[])].map(x=>x.sha256),
            cfg.adapter?'실험용 GGUF 어댑터 · '+cfg.adapter.path+' · '+cfg.adapter.sha256:'어댑터 없음',
            '127.0.0.1:8080 · '+cfg.profile.model+' · 문맥 '+cfg.profile.length+' · GPU 레이어 '+(cfg.profile.offload||0),
            '이 연결을 종료하면 직접 시작한 서버도 종료됩니다. 코드 전송은 매번 별도 승인합니다.']:
            ['unsloth/Qwen4-35B-A3B-GGUF · UD-Q4_K_XL · Apache-2.0',params.base,
             '관리 모델 1.0.0 · 3260a77d6f04ad2a5b227b1915b6a1d148140fad',
             ['cancel','remove'].includes(params.action)?'해당 버전의 관리 파일과 중간본만 삭제합니다. 사용자 파일은 보존됩니다.':
             'Hugging Face와 해당 CDN에 파일 경로와 범위를 요청합니다. 최대 36,239,364,384 bytes · 소스 코드와 인증 정보는 전송하지 않습니다.'];
        const choice=await win.showWarningMessage('QAgent · '+text+' 진행 여부를 확인하세요.',{modal:true,detail:detail.join('\n')},text);
        if(choice!==text||this.client!==b||this.active!==e.request||!ws.isTrusted||!permitted())return b.cancel(e.request);
        b.confirmLocal(e,params);
    }
    private async localServer(verify=false,initial=false){
        this.requireLocal();
        const b=this.client,entry=restored(this.library());
        if(!entry?.assets||!this.model.managed)throw Error('먼저 로컬 모델 설정에서 사용자 GGUF 프로필을 선택하세요. 외부 서버는 관리하지 않습니다.');
        const action=verify?'verify':initial?'start':(await win.showQuickPick([
            {label:'시작',key:'start'},{label:'재시작',key:'restart'},{label:'종료',key:'stop'},
            {label:'SHA-256 검사',key:'verify'}],{title:entry.label+' · '+this.model.connection}))?.key;
        if(!action||b!==this.client||!permitted())return;
        const config={profile:entry.profile,...entry.assets};
        try{
            const result=await this.request('localAction',action==='stop'?{action}:{action,config});
            if(result.verified){this.info('실행 파일과 GGUF 전체 SHA-256 일치 · '+(result.pinned?'고정 배포본':'사용자 입력 해시 기준'));return;}
            this.model=result;
            this.expire();this.diagnostics.clear();
            this.add({role:'model',data:result});
        }catch(err){
            if(b===this.client&&permitted())this.model=await this.request('model').catch(()=>({}));
            throw err;
        }finally{this.header();}
    }
    private probe=(size:number,context:number,pinned:boolean)=>this.request('hardware',{size,context,pinned});
    private async devices(){
        this.requireLocal();
        const h=await this.request('hardware');
        const runtime=await this.inventory('runtimeStatus');
        const summary=[runtime.os+' · '+runtime.arch+(runtime.wsl?' · WSL':''),'Python '+this.installInfo!.python+' · SQLite FTS5 · 색인 연결됨',h.cpu+' · '+h.threads+' 스레드','RAM 여유 '+h.available+' / '+h.ram+' MiB',
            h.gpu?h.gpu+' · VRAM 여유 '+h.free+' / '+h.vram+' MiB':'단일 NVIDIA GPU 미확인',
            'Qwen4 35B UD-Q4_K_XL · 문맥 16384 · '+(h.offload===null?'추천 보류':h.offload?'GPU '+h.offload+' 레이어 요청':'CPU 후보'),
            h.reason,'디스크 여유 '+(runtime.free/1073741824).toFixed(2)+' GiB',
            runtime.binary?'llama.cpp 관리본 확인':runtime.existing.length?'기존 실행 파일 후보 · '+runtime.existing.join(', '):'관리 실행 환경 미설치',
            runtime.missing.length?'필요한 라이브러리 미확인 · '+runtime.missing.join(', '):'필요한 시스템 라이브러리 파일 확인',
            runtime.compatible?'자동 설치 대상 · Ubuntu 24.04 x64':'자동 설치 대상 외 · 기본 모드를 계속 사용할 수 있습니다.',
            '기기별 실행 가능 여부를 보장하지 않습니다.'].join('\n');
        this.health=this.health.replace(/GPU · 확인 보류|장치 확인[\s\S]*$/,'').trimEnd()+'\n장치 확인\n'+summary;
        this.header();
        return {summary,h,runtime};
    }
    private async inventory(action='status'){
        this.requireLocal();
        const base=this.ctx.globalStorageUri.fsPath;
        await ws.fs.createDirectory(this.ctx.globalStorageUri);
        await validateFolder(base,[this.builtin(),this.client!.root,this.ctx.extensionPath]);
        this.requireLocal();
        try{return await this.request('catalogAction',{base,action});}
        catch(e){
            if(['install','resume','retry'].includes(action)&&e instanceof Error&&e.message.startsWith('사용자 취소'))
                throw Error('설치 중지 · 설치 및 복구에서 중간본을 재개하거나 전송 취소로 삭제하세요.');
            throw e;
        }
    }
    private async catalog():Promise<void>{
        const b=this.client;
        const row=await this.inventory();
        const gb=(n:number)=>(n/1073741824).toFixed(2)+' GiB';
        const existing=!!row.cache||!!row.installed;
        const entries=[{label:'배포처 · 리비전 · SHA-256',key:'details'}];
        if(existing)entries.unshift({label:'보유 모델로 설정 · '+(row.cache||row.installed).owner,key:'use'});
        const known=this.library().entries.find(e=>e.assets?.gguf?.sha256===row.files[0].sha256);
        if(!existing){
            if(known)entries.unshift({label:'저장한 프로필 확인 · '+known.label,key:'profiles'});
            if(!known||!await lstat(known.assets!.gguf.path).catch(()=>false)){
                if(row.status==='damaged')entries.push({label:'손상 조각 격리 후 재시도',key:'retry'});
                else if(['paused','missing','verified'].includes(row.status))entries.push({label:'재개 · 완료 조각 건너뛰기',key:'resume'});
                else entries.push({label:'설치 · 보유 중이면 모델 파일 선택을 사용하세요',key:'install'});
            }
        }
        if(row.status!=='empty')entries.push(row.active?{label:'관리 모델 제거',key:'remove'}:{label:'전송 취소 · 중간본 삭제',key:'cancel'});
        const action=(await win.showQuickPick(entries,{title:'Qwen4 · '+row.status+' · '+gb(row.done)+' / '+gb(row.total),
            placeHolder:'필요 '+gb(row.required)+' · 여유 '+gb(row.free)+' · Esc로 다운로드 일시 중지'}))?.key;
        if(!action||b!==this.client)return;
        if(action==='profiles')return this.selectProvider();
        if(action==='use')return this.setup();
        if(action==='details'){
            await win.showInformationMessage(row.repo,{modal:true,detail:[row.revision,row.license,...row.urls,
                ...row.files.map((r:Row)=>r.name+' · '+r.size+' bytes\n'+r.sha256)].join('\n')});return;
        }
        if(this.model.ready&&['remove','cancel'].includes(action))throw Error('먼저 관리 서버를 종료하세요.');
        if(!['remove','cancel'].includes(action)&&row.free<row.required)throw Error('디스크 여유가 부족합니다.');
        const result=await this.inventory(action);
        this.info('QAgent 관리 모델 · '+result.status+' · '+gb(result.done));
        if(result.active&&await win.showInformationMessage('두 조각 검증 완료','프로필 설정')==='프로필 설정')await this.setup();
    }
    private async runtime(){
        const state=await this.inventory('runtimeStatus');
        if(state.binary){this.info('실행 환경 확인 완료 · 로컬 모델 설정을 선택하세요.');return;}
        if(!state.compatible||state.free<state.required)throw Error('실행 환경 자동 설치 조건을 확인하세요. Ubuntu 24.04 x64 · RTX 5090 · CUDA 12.8 · 여유 1 GiB. '+state.missing.join(', ')+' · 기존 파일은 직접 선택할 수 있습니다.');
        const completed=await this.inventory('runtimeInstall');
        if(completed.binary&&await win.showInformationMessage('실행 환경 설치 및 검증 완료','모델 설정 계속')==='모델 설정 계속')await this.setup();
    }
    private async setup():Promise<void>{
        const b=this.client,{summary,h,runtime}=await this.devices();
        const row=await this.inventory();
        if(this.client!==b)return;
        const selected=row.cache||row.installed;
        const preset=recommended(row,h,runtime);
        const options=[{label:'내 GGUF 직접 선택',key:'owned'},{label:'설치 및 복구',key:'catalog'},
            {label:'외부 서버 연결',key:'endpoint'}];
        if(selected)options.unshift({label:selected.owner+' · Qwen4 35B A3B 사용',key:'selected'});
        if(runtime.compatible&&!runtime.binary)options.unshift({label:'공식 llama.cpp 설치 · 1 GiB 여유 필요',key:'runtime'});
        if(preset)options.unshift({label:'추천 설정 사용 · 고급 설정은 프로필 수정에서 변경',key:'preset'});
        if(!preset&&!runtime.compatible)options.unshift({label:'모델 없이 계속 · 검색과 구현 이유',key:'offline'});
        const known=this.library().entries.filter(e=>e.assets);
        const detail=summary+'\n'+(selected?selected.owner+' · 모델 발견':'추가 공간 '+(row.required/1073741824).toFixed(2)+' GiB')+
            (known.length?'\n저장한 GGUF 프로필 '+known.length+'개':'');
        if(known.length)options.unshift({label:'저장한 프로필 보기',key:'profiles'});
        if(await win.showInformationMessage('내 컴퓨터 진단 결과',{modal:true,detail},'계속')!=='계속'||b!==this.client)return;
        const source=await win.showQuickPick(options,{title:'로컬 모델 설정 · '+(h.gpu||'GPU 미확인'),placeHolder:h.reason});
        if(!source||this.client!==b)return;
        if(source.key==='runtime')return this.runtime();
        if(source.key==='profiles')return this.selectProvider();
        if(source.key==='preset'&&preset){
            const detail=[row.model,row.repo+' · '+row.revision,...row.urls,
                ...row.files.map((f:Row)=>f.sha256),'문맥 16384 · GPU 요청 99 · 스트리밍과 JSON Schema 사용',
                '설정 저장 후 별도 승인 시 전체 해시를 확인하고 서버를 시작합니다.'].join('\n');
            if(await win.showInformationMessage('추천 설정을 저장할까요?',{modal:true,detail},'저장')!=='저장'||this.client!==b)return;
            return this.selectProvider('preset',undefined,preset);
        }
        if(source.key==='catalog')return this.catalog();
        return this.selectProvider(source.key==='selected'?'owned':source.key,source.key==='selected'?selected:undefined);
    }
    private libraryKey(){return 'profiles15.'+this.client!.project;}
    private library(){return this.ctx.workspaceState.get<Library>(this.libraryKey())||{entries:[]};}
    private async selectProvider(start='',selected?:Row,preset?:Entry){
        const prior=this.client;
        if(!prior||!ws.isTrusted||!this.folder)return;
        const lib=this.library();
        const choices=[
            ['offline','모델 없이 시작','로컬 검색과 구현 이유'],
            ['cpu','내 CPU 모델','GGUF와 CPU용 llama.cpp 준비'],
            ['gpu','내 GPU 모델','GGUF와 GPU용 llama.cpp 준비'],
            ['compatible','호환 서버 연결','로컬 llama.cpp 또는 원격 HTTPS'],
            ['openai','OpenAI API','외부 전송 · 건별 동의'],
            ['mock','mock · 고정 응답 검사','실제 AI 사용 없음'],
            ['fixture','합성 예제 전용','실제 AI 사용 없음']];
        if(!this.installInfo?.builtin)for(const k of ['llama','qlora-a','qlora-b'])choices.push([k,k,'연구용 엔진 전용']);
        let options=choices.map(([key,label,description])=>({key,label,description}));
        if(start==='owned')options=options.filter(x=>['cpu','gpu'].includes(x.key));
        if(start==='api')options=options.filter(x=>['compatible','openai'].includes(x.key));
        if(!start)options=options.filter(x=>x.key!=='openai');
        if(!start)options.unshift(...lib.entries.map(e=>({key:e.id,label:e.label,description:'저장됨 · '+e.profile.name})));
        const picked=preset?'gpu':start==='offline'?'offline':start==='endpoint'?'compatible':
            (await win.showQuickPick(options,{title:'공급자 선택 · 저장만으로 모델을 시작하거나 코드를 보내지 않습니다',matchOnDescription:true}))?.key;
        if(!picked)return;
        let entry=lib.entries.find(e=>e.id===picked);
        const name=entry?.profile.name||picked;
        let data:Row={name},next:Library={...lib,last:undefined};
        let deleted=false;
        if(preset){
            let i=1;
            const label=preset.label;
            while(lib.entries.some(e=>e.label===preset.label))preset.label=label+' '+(++i);
            entry=preset;
        }else if(entry){
            const act=await win.showQuickPick(['사용','수정','삭제',...(entry.assets?['로컬 실행 구성 저장']:[])],{title:entry.label+' · '+entry.profile.model});
            if(!act)return;
            if(act==='로컬 실행 구성 저장'){
                const dest=await win.showSaveDialog({title:'인증 정보 없는 실행 구성 · 프로젝트 밖에 새 파일로 저장',filters:{JSON:['json']}});
                if(!dest||dest.scheme!=='file'||prior!==this.client||!ws.isTrusted)return;
                const dir=await realpath(posix.dirname(dest.fsPath));
                if(dir!==posix.dirname(dest.fsPath)||[prior.root,prior.engine].some(p=>dir===p||dir.startsWith(p+'/')))throw Error('프로젝트와 엔진 밖의 실제 폴더를 선택하세요.');
                const file=await open(dest.fsPath,'wx',0o600);
                try{await file.writeFile(JSON.stringify({profile:entry.profile,...entry.assets},null,2));}finally{await file.close();}
                this.info('구성 저장 완료 · 직접 실행 전 파일과 해시를 확인하세요.');return;
            }
            if(act==='삭제'){
                if(await win.showWarningMessage('프로필을 삭제하고 모델 없이 시작할까요? 인증 저장소는 별도로 관리합니다.',{modal:true},'삭제')!=='삭제')return;
                next={...store(lib,entry,true),last:undefined};data={name:'offline'};deleted=true;
            }else if(act==='수정'){
                entry=await configure(name,prior.root,entry,undefined,permitted()&&this.installInfo?.builtin?this.probe:undefined);if(!entry)return;
            }
        }else if(['compatible','openai','cpu','gpu'].includes(name)){
            entry=await configure(name,prior.root,undefined,selected,permitted()&&this.installInfo?.builtin?this.probe:undefined);if(!entry)return;
        }
        if(prior!==this.client||this.active||!ws.isTrusted)return;
        if(entry&&!deleted){
            data=entry.profile;
            await this.request('validateProfile',data);
            next=store(lib,entry);
        }
        if(prior!==this.client||!ws.isTrusted)return;
        await this.ctx.workspaceState.update(this.libraryKey(),next);
        if(prior!==this.client||!ws.isTrusted)return;
        this.reset();this.history.create();await this.connect();
        if(!next.last||this.model.fixture)this.model=await this.request('provider',data);
        this.header();this.add({role:'model',data:this.model});
        if(entry?.profile.name==='compatible'&&!deleted){
            this.info('프로필 저장 완료 · 로컬 llama.cpp 서버는 모델 관리의 연결 검사에서 모델 ID를 확인하세요. 그 외 주소는 첫 요청에서 전송 내용을 확인합니다.');
        }
        if(entry?.assets&&!deleted){
            this.info('프로필 저장 완료 · 서버 관리에서 검사와 시작을 선택하세요.');
            if(permitted()&&this.installInfo?.builtin&&await win.showInformationMessage('지금 실행 구성을 확인할까요?','서버 시작 검토')==='서버 시작 검토')
                await this.localServer(false,true);
        }
    }
    private builtin(){return posix.join(this.ctx.extensionPath,'engine');}
    private needsEngine(){
        return ws.isTrusted&&process.platform==='linux'&&(!vs.env.remoteName||vs.env.remoteName==='wsl')&&
            ws.workspaceFolders?.length===1&&ws.workspaceFolders[0].uri.scheme==='file'&&!this.enginePath();
    }
    private enginePath(){
        return this.ctx.workspaceState.get<string>('engine15')||this.builtin();
    }
    private async chooseEngine(){
        if(!ws.isTrusted||process.platform!=='linux'||(vs.env.remoteName && vs.env.remoteName!=='wsl'))
            throw Error('신뢰한 Linux 또는 WSL 창에서 엔진을 선택하세요.');
        const folder=ws.workspaceFolders?.[0];
        const choice=await win.showOpenDialog({title:'QAgent 엔진 디렉터리 선택',canSelectFiles:false,
            canSelectFolders:true,canSelectMany:false,openLabel:'엔진 폴더 확인'});
        if(!choice||choice[0].scheme!=='file'||choice[0].authority)return;
        const info=await installation(choice[0].fsPath);
        if(await win.showWarningMessage('이 엔진의 로컬 코드를 신뢰하고 연결할까요?',
            {modal:true,detail:info.engine+'\n'+info.python+'\n현재 작업 공간의 확장 저장소에 경로만 기억합니다.'},'신뢰하고 연결')!=='신뢰하고 연결')return;
        if(!ws.isTrusted||folder!==ws.workspaceFolders?.[0])throw Error('프로젝트 변경');
        await this.ctx.workspaceState.update('engine15',info.engine);
        this.reset();await this.connect();
    }
    async command(name:string,targets?:vs.Uri[]):Promise<unknown>{
        if(lessons.includes(name))return this.showLesson(name);
        if(name==='openFolder')return vs.commands.executeCommand('workbench.action.files.openFolder');
        // Only native commands are registered for permission changes. No Webview route.
        if(name==='enableExecution'||name==='disableExecution'){
            const grant=name==='enableExecution';
            if(grant){
                if(!ws.isTrusted)throw Error('신뢰한 작업 공간에서만 허용할 수 있습니다.');
                if(executionEnv(process.env,true).QAGENT_ALLOW_MODEL_EXECUTION!=='1')
                    throw Error('CPU 전용, 시뮬레이션 또는 환경 잠금이 설정되어 있습니다. 이 창에서는 허용할 수 없습니다.');
                const epoch=this.generation;
                const answer=await win.showWarningMessage('모델 실행을 허용할까요?',{modal:true,
                    detail:'이 호스트의 신뢰한 모든 프로젝트에 적용됩니다. 모델 선택과 요청별 전송 동의가 별도로 필요합니다. 현재 연결은 초기화됩니다.'},'실행 허용');
                if(answer!=='실행 허용'||!ws.isTrusted||epoch!==this.generation)return;
            }
            await config().update('allowModelExecution',grant,vs.ConfigurationTarget.Global);
            if(!grant&&this.client){
                if(this.active)this.client.cancel(this.active);
                this.reset();
            }
            void win.showInformationMessage(grant?'모델 실행을 허용했습니다. 공급자를 선택하고 요청마다 전송 내용을 확인하세요.':
                '모델 실행을 차단했습니다. 이미 전송한 내용은 회수할 수 없습니다.');
            return;
        }
        if(name==='introDone'){
            await this.ctx.workspaceState.update('introduced19',true);this.header();return;
        }
        if(name==='resetSetup'){
            if(this.active||this.installer.busy)throw Error('작업을 먼저 중단하세요.');
            if(await win.showWarningMessage('내장 분석으로 돌아갈까요?',{modal:true,
                detail:'엔진, 마지막 모델 선택, 연습 파일 위치와 시작 안내를 초기화합니다. 저장된 프로필·인증 정보·대화·파일은 보존합니다.'},'초기화')!=='초기화')return;
            const memory=this.ctx.workspaceState;
            for(const key of memory.keys().filter(k=>k.startsWith('profiles15.'))){
                const lib=memory.get<Library>(key);
                if(lib?.entries)await memory.update(key,{entries:lib.entries});
            }
            for(const key of ['engine15','sample19','introduced19'])await memory.update(key,undefined);
            this.reset();this.history.create();await this.connect();return;
        }
        if(name==='help'){
            this.info('저장한 Python 파일에서 우클릭 → 왜 이렇게 구현했나요? 를 선택하세요.\n검색과 수정 계획은 모델 없이 실행합니다. 내 모델은 GGUF와 별도 실행 파일, 서버 연결은 주소와 모델 ID가 필요합니다. 원격 전송은 본문을 보고 매번 결정합니다.\n손상 시 VSIX 재설치 또는 명령 팔레트에서 내장 엔진으로 재설정하세요.');return;
        }
        if(name==='builtin'){
            await this.ctx.workspaceState.update('engine15','');
            this.reset();await this.connect();return;
        }
        if(name==='revoke'){
            if(this.client){const key=this.libraryKey(),lib=this.library();this.client.cancel(this.active);this.reset();await this.ctx.workspaceState.update(key,{entries:lib.entries});}this.history.create();
            this.info('이후 전송을 철회하고 연결을 종료했습니다. 이미 전송된 요청은 회수할 수 없습니다.');return;
        }
        if(name==='cancel'){if(this.pending)this.cancelBuffer();else this.client?.cancel(this.active);return;}
        if(name==='engine'||(name==='reconnect'&&this.needsEngine()))return this.chooseEngine();
        if(name==='doctor'){
            const host=process.platform==='linux'?(vs.env.remoteName==='wsl'?'Remote WSL':'Linux'):'Windows · WSL 창에서 다시 여세요';
            if(process.platform!=='linux'||!ws.isTrusted)throw Error(host+' · 신뢰한 Linux 작업 공간이 필요합니다.');
            await this.connect();
            const detail=this.health+'\n공급자 · '+(this.model.provider||this.model.engine)+'\n'+(this.model.execution_reason||'모델 실행 별도 허용 필요')+'\n가중치·장치·서버는 검사하지 않았습니다.';
            if(this.view?.visible)this.info(detail);else void win.showInformationMessage(detail,{modal:true});
            return;
        }
        if(name==='assets'){
            if(!this.view?.visible)await vs.commands.executeCommand(ns+'.chat.focus');
            this.post({type:'openAssets'});return;
        }
        if(name==='settings')return vs.commands.executeCommand('workbench.action.openSettings','@ext:qagent-lab.qagent-local');
        if(['newChat','reconnect'].includes(name)){
            if(name==='newChat'){
                this.history.create();
                if(this.connected&&this.model.managed&&this.model.ready&&!this.active){
                    const saved=restored(this.library());
                    if(saved){
                        this.model=await this.request('provider',saved.profile);
                        this.expire();this.refs.clear();this.proposals.clear();this.diffs.clear();
                        this.contextFiles.clear();this.diagnostics.clear();this.render();return;
                    }
                }
            }
            this.reset();
        }
        if(!this.view?.visible)await vs.commands.executeCommand(ns+'.chat.focus');
        if(!ws.workspaceFolders?.length){
            if(!['open','newChat'].includes(name)){
                const answer=await win.showInformationMessage('먼저 신뢰하는 프로젝트를 열어 주세요.','폴더 열기','예제 열기');
                if(answer==='폴더 열기')return vs.commands.executeCommand('workbench.action.files.openFolder');
                if(answer==='예제 열기')return this.showLesson('sampleOpen');
            }
            this.render();return;
        }
        if(name==='open'&&this.needsEngine()){this.render();return;}
        await this.connect();
        if(this.active)return;
        if(name==='why'||name==='whyFile'||name==='whyDiff')return this.currentWhy('',name);
        if(name==='whyGit'){
            const git=await win.showQuickPick(['staged','unstaged'],{title:'Git 변경 영역'});
            if(!git)return;
            const paths=await this.request('whyGit',{git});
            const path=await win.showQuickPick(paths.files as string[],{title:'변경 파일'});
            if(path)return this.why({path,git});
            return;
        }
        if(['offline','owned','endpoint','api'].includes(name))return this.selectProvider(name);
        if(['hardware','runtime','localSetup','catalog','connectionTest'].includes(name)&&!permitted()){
            if(executionEnv(process.env,true).QAGENT_ALLOW_MODEL_EXECUTION==='1'){
                const more=await win.showInformationMessage('먼저 모델 실행 허용 명령을 확인하세요. 설정 후 다시 선택해 주세요.','명령 찾기');
                if(more==='명령 찾기')await vs.commands.executeCommand('workbench.action.quickOpen','>QAgent: 모델 실행 허용');
                return;
            }
            this.add({role:'guide',text:'명령 팔레트에서 QAgent: 모델 실행 허용을 선택한 뒤 다시 시도하세요. CPU 전용 또는 시뮬레이션 환경에서는 기본 모드를 사용하세요.'});
            return;
        }
        if(name==='runtime')return this.runtime();
        if(name==='connectionTest'){
            this.requireLocal();
            if(this.model.managed)return this.command('model');
            if(this.model.provider!=='compatible'){this.info('관리 서버 또는 로컬 호환 서버를 선택하세요.');return;}
            const {endpoint,model}=this.model;
            const r=await this.request('localAction',{action:'connectionTest',endpoint,model});
            if(r.connected){this.model.connection='모델 ID 확인됨';this.header();this.info('모델 ID 확인됨 · 추론은 아직 요청하지 않았습니다.');}
            return;
        }
        if(name==='localSetup')return this.setup();
        if(name==='hardware'){
            const {summary}=await this.devices();
            const row=await this.inventory();
            await win.showInformationMessage('장치와 추천',{modal:true,detail:summary+'\n'+(row.cache||row.installed?'고정 모델 발견':'고정 모델 없음 · 필요 '+(row.required/1073741824).toFixed(2)+' GiB')});return;
        }
        if(name==='catalog')return this.catalog();
        if(name==='verifyModel')return this.localServer(true);
        if(name==='switch'&&this.installInfo?.builtin)return this.localServer();
        if(name==='provider')return this.selectProvider();
        if(name==='credential'){
            if(this.model.managed)throw Error('관리 서버는 매번 임시 인증 값을 생성합니다.');
            if(!this.model.endpoint||this.model.execution_allowed!==true)throw Error('실행 허용과 전송 대상 지정이 필요합니다.');
            const id=this.secretName();
            const value=await win.showInputBox({title:this.model.endpoint+' · 인증 값 저장 (빈 값은 삭제)',password:true});
            if(value!==undefined&&id===this.secretName()){
                if(value)await this.ctx.secrets.store(id,value);else await this.ctx.secrets.delete(id);
            }
            return;
        }
        if(actions.includes(name))return this.action(name);
        if(name==='history'){if(await this.history.pick()){this.reset();await this.connect();}return;}
        if(name==='context'){
            for(const p of await this.choose())this.contextFiles.add(p);
            this.ignoreCurrent='';this.header();return;
        }
        if(name==='index'){const r=await this.request('index');this.info('색인 갱신 · '+r.files+'개'+(r.partial?' · 일부 누락':''));return;}
        if(name==='switch'||name==='model'){
            let engine:string|undefined;
            if(name==='switch'){
                if(this.model.execution_allowed!==true)throw Error(this.model.execution_reason||'실행 상태를 먼저 확인하세요.');
                engine=(await win.showQuickPick([{label:'llama.cpp · 기본 16K',value:'llama'},
                    {label:'QLoRA A · 실험 1K',value:'qlora-a'},{label:'QLoRA B · 실험 1K',value:'qlora-b'},
                    {label:'이 설치본의 서버 종료',value:'stop'}],{title:'로컬 모델 프로필'}))?.value;
                if(!engine)return;
                if(this.model.ready && this.model.engine!==engine && await win.showWarningMessage(
                    '이 설치본의 공유 모델 서버를 종료하고 이전 문맥과 검사 유효성을 초기화합니다.',{modal:true},'계속')!=='계속')return;
            }
            const old=this.model.instance;
            try{this.model=await this.request(name,{engine});}
            catch(err){this.model={};this.header();throw err;}
            if(old&&old!==this.model.instance){
                this.diagnostics.clear();this.expire();
                this.info('서버 변경 · 이전 대화와 검사 기록은 참고용입니다. 새 검사를 실행하세요.');
            }
            this.add({role:'model',data:this.model});this.header();return;
        }
        if(name==='undo'||name==='recover'){
            if(this.mode!=='ext4')throw Error('트랜잭션 복구는 ext4 전용입니다. 버퍼 편집은 VS Code의 Undo를 사용하세요.');
            const response=await this.request(name==='undo'?'history':'pending');
            const list=String(response.text).split('\n').filter(x=>/^A\d+\s/.test(x));
            if(!list.length){this.info(response.text);return;}
            const choice=await win.showQuickPick(list,{title:name==='undo'?'되돌릴 적용 번호':'복구할 작업'});
            if(!choice)return;
            const docs=this.snapshot(),epoch=this.changes;
            const r=await this.request(name,{operation:choice.split(' ')[0]},(e,b)=>this.authorize(e,b,docs,epoch));
            this.info(r.text);return;
        }
        if(name==='gitReview'){
            const git=await win.showQuickPick(['staged','unstaged','all'],{title:'Git 변경 영역'});
            if(git)return this.submit('review',suggestions.review,{git});
            return;
        }
        if(name==='reviewFiles'){
            const paths=targets?.map(u=>this.path(u)).filter(Boolean)??await this.choose();
            if(paths.length)return this.submit('review',suggestions.review,{files:paths});
            return;
        }
        if(name==='explain'||name==='reviewFunction'){
            const s=this.selection();
            if(!s.path)throw Error('Python 파일에 커서를 놓으세요.');
            const matches=(s.dirty?await this.memory(s.path):await this.request('select',{files:[s.path]})).symbols.filter((x:Row)=>
                x.kind!=='class'&&x.start<=s.line&&x.end>=s.line).sort((a:Row,b:Row)=>b.start-a.start);
            if(!matches.length)throw Error('커서 위치에서 함수를 찾을 수 없습니다.');
            const fn=matches[0];
            return this.submit(name==='explain'?'ask':'review',name==='explain'?fn.qualified+' 함수의 동작과 주의점을 설명해줘.':suggestions.review,
                {files:[s.path],range:[fn.start,fn.end]});
        }
        if(modes.includes(name)){
            const input=await win.showInputBox({title:'QAgent · '+titles[name],value:suggestions[name]});
            if(input)await this.submit(name,input);
        }
    }
}
export function activate(context:vs.ExtensionContext){
    const ui=new Panel(context);
    context.subscriptions.push(ui,win.registerWebviewViewProvider(ns+'.chat',ui,{webviewOptions:{retainContextWhenHidden:true}}));
    for(const item of context.extension.packageJSON.contributes.commands){
        const name=item.command.split('.')[1];
        context.subscriptions.push(vs.commands.registerCommand(item.command,(first,targets)=>
            ui.guard(()=>ui.command(name,Array.isArray(targets)?targets:first instanceof vs.Uri?[first]:undefined))));
    }
}
