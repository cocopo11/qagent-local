import * as vs from 'vscode';
import {randomBytes} from 'node:crypto';
import {win32 as path} from 'node:path';
import {realpath} from 'node:fs/promises';
import {Native,relative,Row} from './winHost';
import {chooseScope,explainChange,saved,Scope} from './winReview';
import {WinAI,aiActions} from './winAI';

const ws=vs.workspace, win=vs.window;
const prefix='qagentLocal.';
const sampleFiles:Record<string,string>=require('./portfolio.json');
const textId=()=>randomBytes(16).toString('hex');
function page(nonce:string){
    return `<!doctype html><html lang="ko"><head><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-PIN'; script-src 'nonce-PIN'; base-uri 'none'; form-action 'none'">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <style nonce="PIN">
    body{padding:14px;color:var(--vscode-foreground);overflow-wrap:anywhere;line-height:1.55;word-break:keep-all}
    h1{font-size:1.35em;margin:4px 0}h2{font-size:1.06em;margin:0 0 8px}p{margin:6px 0}
    header,section{padding:12px 0;border-bottom:1px solid var(--vscode-panel-border)}
    #badge,.hint,small{color:var(--vscode-descriptionForeground)}
    .buttons{display:flex;gap:6px;flex-wrap:wrap;margin:7px 0}
    button,input,select{font:inherit;box-sizing:border-box;max-width:100%;border:1px solid var(--vscode-contrastBorder,var(--vscode-panel-border));padding:6px 9px;border-radius:3px}
    input,select{width:100%;background:var(--vscode-input-background);color:var(--vscode-input-foreground);margin:5px 0}
    button,summary{cursor:pointer}button{background:var(--vscode-button-secondaryBackground);color:var(--vscode-button-secondaryForeground);flex:1 1 auto}
    button:hover{background:var(--vscode-button-secondaryHoverBackground)}
    .main{display:block;width:100%;background:var(--vscode-button-background);color:var(--vscode-button-foreground)}
    .main:hover{background:var(--vscode-button-hoverBackground)}
    button:disabled{opacity:.65;cursor:wait}button:focus-visible,input:focus-visible,select:focus-visible,summary:focus-visible{outline:2px solid var(--vscode-focusBorder);outline-offset:2px}
    details{margin:9px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;font-family:var(--vscode-editor-font-family)}
    .link{border:none;background:none;color:var(--vscode-textLink-foreground);text-align:left;padding:3px 5px;display:block}
    .card{border-left:2px solid var(--vscode-focusBorder);padding-left:10px;margin:12px 0;white-space:pre-wrap}
    textarea{font:inherit;width:100%;min-height:64px;resize:vertical;box-sizing:border-box;background:var(--vscode-input-background);color:var(--vscode-input-foreground);padding:6px}
    #locations{padding-bottom:6px;margin-bottom:12px}
    .citation{margin:8px 0;padding:4px 0 4px 10px;border-inline-start:2px solid var(--vscode-focusBorder)}
    .citation pre{margin:4px 0;word-break:break-all}
    #feedback{white-space:pre-wrap}#modelStop{color:var(--vscode-errorForeground)}
    [hidden]{display:none!important}
    </style></head><body>
    <header><div id="badge">Windows x64 · 오프라인</div><h1>QAgent Local</h1>
    <div id="status" role="status" aria-live="polite">설치 상태 확인 중…</div>
    <div class="buttons"><button id="doctor">설치 진단</button><button id="folder">Python 폴더 열기</button></div></header>
    <section><h2>코드가 이렇게 동작하는 이유</h2>
    <p>모델 없이 예제의 입력과 호출 순서를 따라가 보세요. 프로젝트 파일은 바뀌지 않습니다.</p>
    <button id="sampleOpen" class="main">1. 예제 프로젝트 열기</button>
    <div class="buttons"><button id="sampleCalls">2. 중복 처리와 호출</button><button id="sampleChange">3. 변경 전후 Diff</button></div></section>
    <main id="result" tabindex="-1" aria-live="polite"></main>
    <section id="project"><h2>내 프로젝트</h2>
    <label for="question">파일명, 함수명 또는 설명할 질문</label>
    <input id="question" placeholder="예: sumpos([2,-1,3]) 계산 과정" maxlength="2000">
    <div class="buttons"><button id="index">색인 갱신</button><button id="search">파일·함수 검색</button></div>
    <p class="hint">저장한 Python 함수에 커서를 두고 선택하세요.</p>
    <button id="why" class="main">왜 이렇게 구현했나요?</button>
    <div class="buttons"><button id="whyFile">파일 전체 설명</button><button id="whyDiff">두 파일의 변경 설명</button></div>
    <button id="whyGit">Git 변경 이유 보기</button>
    <p class="hint">스테이징 전과 후를 구분합니다. 현재 색인된 Python 파일만 비교하며 미추적·삭제 파일과 경로 이동 추적은 제외합니다.</p>
    <div class="buttons"><button id="calls">호출 관계</button><button id="impact">변경 영향</button><button id="diff">두 파일 비교</button></div>
    <label for="level">설명 수준</label><select id="level"><option value="developer">일반 개발자</option><option value="beginner">입문자</option><option value="brief">짧은 설명</option><option value="advanced">심화</option></select></section>
    <p class="hint">정적 분석은 동적 호출을 놓칠 수 있습니다.</p>
    <section><h2>내 컴퓨터에서 AI 사용</h2>
    <p id="connection" role="status"></p>
    <div class="buttons"><button id="modelManage" hidden>모델 설치 및 관리</button>
    <button id="modelStart">llama.cpp와 GGUF 선택</button>
    <button id="modelAttach" hidden>기존 서버 연결</button>
    <button id="modelStop">취소 및 종료</button></div>
    <button id="gpuDiagnose" hidden>GPU 점유 진단</button>
    <div id="prompt" hidden>
    <label for="task">구현 요구사항 또는 리뷰 관점</label>
    <textarea id="task" maxlength="2000" placeholder="예: 환불액은 결제액에서 수수료를 빼되 최소 0원"></textarea>
    <p class="hint">저장한 최상위 함수에 커서를 두세요. 새 구현은 def와 pass를 먼저 작성하세요.</p>
    <div class="buttons"><button id="review">코드 리뷰</button><button id="fix">수정 제안</button><button id="generate">함수 구현</button></div>
    <div class="buttons"><button id="reviewFiles">여러 파일 리뷰</button><button id="gitReview">Git 변경 리뷰</button></div>
    <p class="hint">파일 리뷰는 선택한 원문 전체를, Git 리뷰는 변경 구간을 보냅니다. 전송 전 내용을 확인하세요.</p></div>
    <section id="locations" aria-label="리뷰 위치 대조" aria-live="polite" hidden></section>
    <div id="feedback" role="status"></div>
    <div id="draft" hidden>
    <div class="buttons"><button id="proposalDiff">Diff 다시 열기</button><button id="whyProposal">수정안 변경 설명</button></div>
    <p><label for="cases">검사 예시 · 모델에 전송하지 않음</label></p>
    <textarea id="cases" maxlength="8000" placeholder='[{"args":[3,5],"expected":0}]'></textarea>
    <div class="buttons"><button id="compareExamples">정적 계산</button><button id="isolated">WSL2 격리 검사</button></div>
    <p class="hint">정수·목록 함수의 입력과 기대값을 대조합니다. 자동 저장을 꺼야 적용할 수 있습니다.</p>
    <button id="projectTests" hidden>프로젝트 테스트 · WSL2</button>
    <p id="projectHint" class="hint" hidden>선택 사항입니다. 실행을 승인하면 변경안이 모든 테스트를 통과해야 적용할 수 있습니다.</p>
    <button id="applyBuffer" class="main" hidden>검토한 변경을 버퍼에 적용</button></div>
    <button id="undoBuffer" hidden>미저장 변경 되돌리기</button>
    <details id="recovery"><summary>저장 후 복원</summary>
    <p class="hint">적용할 때 복원본을 보관한 파일을 열고 선택하세요. 모델 없이 복원할 수 있습니다.</p>
    <div class="buttons"><button id="restoreSaved">복원 Diff 보기</button><button id="deleteSaved">복원본 삭제</button></div>
    </details></section>
    <script nonce="PIN">
    const api=acquireVsCodeApi(), node=id=>document.getElementById(id), out=node('result');
    const send=(op,extra={})=>api.postMessage({op,text:node('question').value,...extra});
    document.querySelectorAll('button').forEach(btn=>btn.onclick=()=>send(btn.id,
        {task:node('task').value,cases:node('cases').value}));
    for(const op of ['modelManage','projectTests','restoreSaved','deleteSaved'])node(op).onclick=()=>api.postMessage({op});
    for(const op of ['reviewFiles','gitReview'])node(op).onclick=()=>api.postMessage({op,task:node('task').value});
    for(const op of ['whyDiff','whyGit','whyFile','whyProposal'])node(op).onclick=()=>send(op);
    node('modelAttach').onclick=()=>api.postMessage({op:'modelAttach'});
    node('gpuDiagnose').onclick=()=>api.postMessage({op:'gpuDiagnose'});
    node('cases').oninput=()=>{node('applyBuffer').hidden=true;send('casesChanged')};
    node('question').onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)send('search')};
    node('level').onchange=e=>send('level',{value:e.target.value});
    function add(parent,tag,label,cls){const n=document.createElement(tag);n.textContent=label||'';if(cls)n.className=cls;parent.append(n);return n}
    function showLocations(rows){
        const box=node('locations');
        box.replaceChildren();box.hidden=!rows;
        if(!rows)return;
        add(box,'h2','전송한 원문과 위치 대조');
        if(!rows.length){
            add(box,'p','대조할 줄 번호를 찾지 못했습니다. 리뷰 내용을 직접 확인하세요.','hint');
            return;
        }
        for(const row of rows){
            if(row.status==='limit'){add(box,'p','앞의 12개 위치까지 대조했습니다.','hint');break}
            const where=(row.path?row.path+' ':'')+row.line+'행';
            const label={
                match:'인용 일치',lineOnly:'줄 범위만 확인',outside:'전송 범위 밖 또는 빈 줄',
                mismatch:'위치 확인 필요',ambiguous:'여러 곳에 일치',unknown:'파일 확인 필요'
            }[row.status]||'확인 필요';
            const item=add(box,'div','','citation');
            add(item,'strong',label+' · '+where);
            if(row.actual){
                const version={WORKTREE:'저장 파일',HEAD:'마지막 커밋',INDEX:'스테이징본'}[row.version];
                add(item,'div',version+' '+row.actual+'행에 인용한 코드가 있습니다.');
                add(item,'pre',row.source);
            }else if(row.status==='mismatch'){
                add(item,'div','해당 줄에서 인용한 코드를 찾지 못했습니다.');
            }else if(row.status==='lineOnly'){
                add(item,'div','코드 인용이 불충분해 줄 번호의 범위만 대조했습니다.');
            }
        }
        add(box,'small','인용 위치를 대조한 결과입니다. 리뷰의 판단과 수정 방법은 직접 확인하세요.');
    }
    window.addEventListener('message',({data:m})=>{
        if(m.level)node('level').value=m.level;
        if(m.status)node('status').textContent=m.status;
        if(m.busy!==undefined){
            document.querySelectorAll('button,textarea').forEach(b=>b.disabled=m.busy&&b.id!=='modelStop');
        }
        if(m.ai){
            const a=m.ai;
            node('badge').textContent=a.endpoint?'Windows x64 · 로컬 AI':'Windows x64 · 오프라인';
            const noFolder=a.hasFolder===false;
            node('connection').textContent=noFolder?'Python 폴더 열기에서 신뢰하는 로컬 프로젝트 한 개를 여세요. 작업 폴더를 신뢰할 때만 AI와 복원 기능을 사용할 수 있습니다.':a.endpoint||(a.allowed?'처음이라면 모델 설치 및 관리에서 시작하세요. 이미 파일이 있으면 직접 선택할 수 있습니다. 기존 서버 연결에는 인증 키와 WSL2가 필요합니다.':'기본 차단 · 명령 팔레트에서 QAgent: 모델 실행 허용을 선택하세요.');
            node('modelManage').hidden=noFolder||!!a.endpoint||!a.allowed;
            node('recovery').hidden=noFolder;
            node('modelAttach').hidden=noFolder||!a.canAttach||!!a.endpoint;
            node('modelStop').textContent=a.attached?'연결 해제':'취소 및 종료';
            node('modelStart').hidden=noFolder||!!a.endpoint||!a.allowed;
            node('gpuDiagnose').hidden=noFolder||!a.canDiagnose||!!a.endpoint;
            node('prompt').hidden=!a.endpoint;
            node('draft').hidden=!a.proposal;
            node('projectTests').hidden=node('projectHint').hidden=!a.examples;
            node('applyBuffer').hidden=!a.checked;
            node('undoBuffer').hidden=!a.undo;
            if(a.message!==undefined){
                showLocations(a.locations);
                node('feedback').textContent=a.message;
            }
        }
        if(m.error){
            out.replaceChildren();add(out,'p',m.error).setAttribute('role','alert');
            if(m.setup)add(out,'button','Python 공식 설치 안내').onclick=()=>send('guide');
            out.focus();return
        }
        if(!m.result)return;
        const r=m.result;out.replaceChildren();add(out,'h2',m.title);
        const close=add(out,'button','결과 접고 내 프로젝트로','link');
        close.onclick=()=>{out.replaceChildren();node('question').focus()};
        if(r.summary)add(out,'div',r.summary,'hint');
        if(r.text&&!r.items)add(out,'p',r.text);
        const link=(parent,i)=>{
            const x=r.links[i];if(!x)return;
            const button=add(parent,'button',(x.label?x.label+' · ':'')+(r.identity?x.version+' · ':'')+x.path+':'+x.line,'link');
            button.onclick=()=>send('locate',{i,stamp:r.stamp,ticket:r.ticket});
            if(x.excerpt){const d=add(parent,'details');add(d,'summary','상세 근거');add(d,'pre',x.excerpt)}
        };
        (r.items||[]).forEach((x,i)=>{
            const block=add(out,i<3?'div':'details','','card');
            add(block,i<3?'strong':'summary',x.topic+' · '+({fact:'원문',inferred:'추정',unknown:'한계',stated:'문서'}[x.kind]||'정적 분석'));
            add(block,'p',x.text);x.refs.slice(0,6).forEach(j=>link(block,j));
        });
        if(r.links?.length){
            add(out,'h2',r.items?'원문으로 이동':'검색·분석 결과');
            const seen=new Set();r.links.forEach((x,i)=>{const key=x.version+':'+x.path+':'+x.line;if(!seen.has(key)){seen.add(key);link(out,i)}});
        }else if(r.links)add(out,'p','일치하는 항목이 없습니다.');
        out.focus({preventScroll:true});out.scrollIntoView({block:'start'});
    });
    send('ready');
    </script></body></html>`.replaceAll('PIN',nonce);
}

class Sidebar implements vs.WebviewViewProvider,vs.Disposable {
    private view?:vs.WebviewView;
    private pending=false;
    private initialized=false;
    private queue?:string;

    async command(op:string){
        if(!this.initialized){this.queue=op;return;}
        return this.action(op);
    }
    private native:Native;
    readonly ai:WinAI;
    private evidence?:{folder?:string,bodies?:Record<string,string>,result:Row,scope?:Scope};
    private previews=new Map<string,string>();
    private level(){return ws.getConfiguration('qagentLocal').get<string>('explanationLevel','developer');}
    constructor(private ctx:vs.ExtensionContext){
        this.native=new Native(path.join(ctx.extensionPath,'engine'),()=>ws.workspaceFolders?.map(f=>f.uri.fsPath)||[]);
        this.ai=new WinAI(this.native,{secrets:ctx.secrets,post:data=>this.post(data),folder:()=>this.workspace(),
            preview:(file,body)=>this.preview(file,body),diff:(name,a,b)=>this.showDiff(name,a,b)});
        ctx.subscriptions.push(ws.onDidSaveTextDocument(doc=>this.ai.saved(doc)),ws.onDidChangeWorkspaceFolders(()=>this.ai.stop()),
            ws.onDidChangeConfiguration(e=>{if(e.affectsConfiguration('qagentLocal.allowModelExecution'))this.ai.stop();}));
        ctx.subscriptions.push(ws.registerTextDocumentContentProvider('qagent-preview',{
            provideTextDocumentContent:uri=>this.previews.get(uri.toString())||''
        }),ws.onDidCloseTextDocument(doc=>this.previews.delete(doc.uri.toString())));
    }
    private preview(file:string,body:string){
        const uri=vs.Uri.from({scheme:'qagent-preview',path:'/'+textId()+'/'+path.basename(file)});
        this.previews.set(uri.toString(),body);
        return uri;
    }
    private post(data:Row){void this.view?.webview.postMessage(data);}
    resolveWebviewView(view:vs.WebviewView){
        this.view=view;
        view.webview.options={enableScripts:true,localResourceRoots:[]};
        view.webview.onDidReceiveMessage(m=>{
            if(this.view===view&&m&&typeof m.op==='string')void this.action(m.op,m);
        },undefined,this.ctx.subscriptions);
        view.onDidDispose(()=>{if(view===this.view){this.view=undefined;this.initialized=false;this.ai.stop();}});
        view.webview.html=page(textId());
    }
    private workspace(){
        const roots=ws.workspaceFolders;
        if(roots?.length!==1||roots[0].uri.scheme!=='file'||roots[0].uri.authority)
            throw Error('Python 폴더 열기에서 신뢰하는 로컬 프로젝트 한 개를 선택하세요.');
        return roots[0].uri.fsPath;
    }
    private async jump(m:Row){
        const e=this.evidence;
        if(!e||m.ticket!==e.result.ticket||m.stamp!==e.result.stamp||!Number.isInteger(m.i))throw Error('근거를 다시 분석하세요.');
        const x=e.result.links[m.i];
        if(!x)throw Error('근거가 만료되었습니다.');
        let uri:vs.Uri;
        if(e.scope){
            const scope=e.scope;
            this.checkFolder(scope.folder);
            saved(vs,scope);
            if(scope.area==='proposal'){
                const current=await this.ai.proposalScope();
                if(current.paths[0]!==scope.paths[0]||current.after!==scope.after)throw Error('변경안이 달라졌습니다.');
            }
            const plan=await this.native.call({...scope,op:'diffPlan'});
            this.checkFolder(scope.folder);
            saved(vs,scope);
            if(plan.identity!==e.result.identity||![plan.before,plan.after].includes(x.version))throw Error('변경 근거가 만료됐습니다.');
            uri=this.preview(x.version+' · '+path.basename(x.path),x.version===plan.before?plan.left:plan.right);
        }else if(e.bodies)uri=this.preview(x.path,e.bodies[x.path]);
        else{
            if(!e.folder||e.folder!==this.workspace())throw Error('폴더가 변경되었습니다.');
            const proof=await this.native.call({op:'locate',folder:e.folder,path:x.path,stamp:m.stamp});
            const name=path.join(e.folder,proof.path);
            if(!ws.isTrusted||relative(e.folder,name)!==x.path||(await realpath(name)).toLowerCase()!==name.toLowerCase())
                throw Error('프로젝트 외부 경로입니다.');
            uri=vs.Uri.file(name);
            const doc=await ws.openTextDocument(uri);
            if(doc.isDirty||doc.getText().replace(/\r\n/g,'\n')!==proof.body.replace(/\r\n/g,'\n'))
                throw Error('원문이 변경됐습니다. 저장한 뒤 다시 분석하세요.');
        }
        const editor=await win.showTextDocument(uri,{preview:true});
        const line=editor.document.lineAt(x.line-1);
        editor.selection=new vs.Selection(line.range.start,line.range.end);
        editor.revealRange(line.range,vs.TextEditorRevealType.InCenterIfOutsideViewport);
    }
    private checkFolder(folder:string){
        if(!ws.isTrusted||vs.env.remoteName||this.workspace()!==folder)throw Error('신뢰 상태 또는 작업 폴더가 변경됐습니다.');
    }
    private showDiff(name:string,left:string,right:string){
        return vs.commands.executeCommand('vscode.diff',this.preview('이전.py',left),this.preview('이후.py',right),name+' · 읽기 전용');
    }
    async action(op:string,m:Row={}){
        if(op==='modelStop'){this.ai.stop();return;}
        if(op==='casesChanged'){this.ai.invalidateCases();return;}
        if(this.pending)return;
        this.pending=true;
        const text=typeof m.text==='string'?m.text:'';
        this.post({busy:true});
        try{
            if(!ws.isTrusted||vs.env.remoteName||process.platform!=='win32'||process.arch!=='x64')
                throw Error('신뢰하는 Windows 11 x64 로컬 창을 사용하세요.');
            if(aiActions.includes(op)){
                return await this.ai.action(op,typeof m.task==='string'?m.task:'',typeof m.cases==='string'?m.cases:'');
            }
            if(op==='ready'||op==='doctor'){
                this.ai.state();
                const r=await this.native.call({op:'doctor'});
                if(r.platform!=='win32'||r.bits!==64||!/^3\.(12|13|14)\./.test(r.python)||!r.fts5||!r.isolated)
                    throw Error('Windows x64 Python 3.12~3.14와 SQLite FTS5가 필요합니다.');
                this.post({level:this.level(),status:'Python '+r.python+' · SQLite '+r.sqlite+' FTS5 · 준비됨'});
                return r;
            }
            if(op==='guide'){
                if(await win.showInformationMessage('브라우저로 python.org의 Windows 설치 안내를 열까요?',{modal:true},'안내 열기')==='안내 열기')
                    await vs.env.openExternal(vs.Uri.parse('https://www.python.org/downloads/windows/'));
                return;
            }
            if(op==='level'){
                if(['beginner','developer','brief','advanced'].includes(m.value))
                    await ws.getConfiguration('qagentLocal').update('explanationLevel',m.value,vs.ConfigurationTarget.Global);
                return;
            }
            if(op==='folder'){
                const picked=await win.showOpenDialog({canSelectFolders:true,canSelectFiles:false,canSelectMany:false,openLabel:'Python 프로젝트 열기'});
                if(picked?.[0]?.scheme==='file'&&!picked[0].authority)await vs.commands.executeCommand('vscode.openFolder',picked[0],true);
                return;
            }
            if(op==='locate'){await this.jump(m);return;}
            let bodies:Record<string,string>|undefined,folder:string|undefined,result:Row,title:string,scope:Scope|undefined;
            if(['sampleOpen','sampleCalls','sampleChange'].includes(op)){
                const first=op==='sampleOpen',change=op==='sampleChange';
                bodies={...sampleFiles};
                if(change)bodies['ledger.py']=bodies['ledger.py'].replace('return False','return True');
                title=first?'양수만 더하는 이유':change?'중복 허용 후 결과':'중복 제거와 파일 간 호출';
                result=await this.native.call({op:'sample',bodies,path:first?'balance.py':'batch.py',
                    cursor:first?1:3,text:first?'sumpos([2,-1,3])의 계산 과정을 보여 주세요':'count(["a", None, "a", "b"])의 결과와 호출 순서를 보여 주세요'});
                if(change)await this.showDiff('중복 처리 변경 전후',sampleFiles['ledger.py'],bodies['ledger.py']);
            }else{
                folder=this.workspace();
                if(op==='index'||op==='search'){
                    title=op==='index'?'색인 완료':'파일과 함수';
                    result=await this.native.call({op,folder,text:op==='search'?text:''});
                }else if(['whyDiff','whyGit','whyProposal'].includes(op)){
                    const here=folder,check=()=>this.checkFolder(here);
                    scope=op==='whyProposal'?await this.ai.proposalScope():await chooseScope(vs,this.native,here,op,check);
                    if(!scope)return;
                    const change=await explainChange(vs,this.native,scope,text,this.level(),check);
                    if(!change)return;
                    const {plan,index}=change;
                    result=change.result;
                    title=plan.before+' → '+plan.after+' · 변경 '+(index+1)+'/'+plan.hunks.length;
                    await this.showDiff(scope.paths.join(' ↔ ')+' · '+title,plan.left,plan.right);
                    check();
                }else if(op==='diff'){
                    const picked=await win.showOpenDialog({defaultUri:vs.Uri.file(folder),filters:{Python:['py']},canSelectMany:true,openLabel:'같은 프로젝트의 두 파일 비교'});
                    if(!picked)return;
                    if(picked.length!==2)throw Error('파일 두 개를 선택하세요.');
                    const index=await this.native.call({op:'index',folder});
                    const pair=[];
                    for(const uri of picked){
                        const rel=relative(folder,uri.fsPath);
                        if(!rel||uri.scheme!=='file'||uri.authority)throw Error('프로젝트 안의 Python 파일만 비교합니다.');
                        pair.push(await this.native.call({op:'locate',folder,path:rel,stamp:index.stamp}));
                    }
                    await this.showDiff(pair[0].path+' ↔ '+pair[1].path,pair[0].body,pair[1].body);
                    return;
                }else if(['why','whyFile','calls','impact'].includes(op)){
                    const editor=win.activeTextEditor,doc=editor?.document;
                    const file=doc&&doc.uri.scheme==='file'&&!doc.uri.authority&&relative(folder,doc.uri.fsPath);
                    if(!file||!editor||doc?.isDirty||!file.toLowerCase().endsWith('.py'))throw Error('저장한 Python 파일의 함수 안에 커서를 두세요.');
                    title=op==='whyFile'?'파일 전체 설명 · '+file:op==='why'?'구현 이유':op==='calls'?'호출 관계':'변경 영향';
                    result=await this.native.call({op:op==='impact'||op==='whyFile'?op:'why',folder,path:file,text,level:this.level(),
                        focus:op==='calls'?'calls':'why',cursor:editor.selection.active.line+1});
                }else return;
            }
            result.summary='정적 분석 · '+result.files+'개 파일 · 함수 '+result.functions+'개 · 구문 오류 '+result.errors+'개 · 제외 '+result.excluded+'개';
            if(typeof result.calculated==='number')result.summary+=' · 계산 결과 '+result.calculated;
            if(folder)this.checkFolder(folder);
            result.ticket=textId();
            this.evidence={bodies,folder,result,scope};
            this.post({title,result});
        }catch(e){
            const error=e instanceof Error&&!('code' in e)?e.message:'경로와 설치 권한을 확인한 후 다시 시도하세요.';
            if(aiActions.includes(op)){this.ai.state(error);return;}
            this.post({error,setup:op==='ready'||op==='doctor',status:op==='ready'||op==='doctor'?'설치 확인 필요':undefined});
            if(!this.view)void win.showWarningMessage(error);
        }finally{
            this.pending=false;
            this.post({busy:false});
            if(op==='ready'){
                this.initialized=true;
                const next=this.queue;
                this.queue=undefined;
                if(next&&next!=='doctor')await this.action(next);
            }
        }
    }
    dispose(){this.view=undefined;this.ai.stop();this.native.dispose();this.previews.clear();this.evidence=undefined;}
}

export function activate(ctx:vs.ExtensionContext){
    const panel=new Sidebar(ctx);
    ctx.subscriptions.push(panel,win.registerWebviewViewProvider(prefix+'chat',panel,{webviewOptions:{retainContextWhenHidden:true}}));
    for(const op of ['enableExecution','disableExecution']){
        ctx.subscriptions.push(vs.commands.registerCommand(prefix+op,async()=>{
            try{await panel.ai.permissionCommand(op==='enableExecution');}
            catch(e){void win.showWarningMessage(e instanceof Error?e.message:'권한을 확인하세요.');}
        }));
    }
    ctx.subscriptions.push(vs.commands.registerCommand(prefix+'revoke',()=>panel.ai.stop()));
    for(const op of ['open','index','why','explain','doctor','diff','search','impact','calls','whyFile','whyGit','whyDiff','whyProposal','reviewFiles','gitReview']){
        ctx.subscriptions.push(vs.commands.registerCommand(prefix+op,async()=>{
            await vs.commands.executeCommand(prefix+'chat.focus');
            if(op!=='open')return panel.command(op==='explain'?'why':op);
        }));
    }
}
