const test=require('node:test'),assert=require('node:assert/strict');
const path=require('node:path'),fs=require('node:fs'),{JSDOM}=require('jsdom');
const {Transfer,preferences,validateFolder}=require('../dist/distribution');
const {allowed}=require('../dist/core');
const {html}=require('../dist/view');
const engine=path.resolve(__dirname,'../engine');
function tmp(t){
    const d=fs.mkdtempSync('/tmp/qa19-');
    t.after(()=>fs.rmSync(d,{recursive:true,force:true}));return d;
}
test('전송 경계 · 키/명령 허용 목록과 사용자 경로',async t=>{
    const home=tmp(t);
    const request={type:'asset',action:'install',key:'draft'};
    assert(allowed(request));
    for(const v of [{key:'low'},{action:'execute'},{url:'https://example.invalid'},{folder:'/tmp'}])
        assert(!allowed({...request,...v}));
    assert.equal(preferences({key:'low'}).key,'draft');
    assert.equal(preferences({folder:'../path'}).folder,undefined);
    await assert.rejects(validateFolder(home,[home]));
    await assert.rejects(validateFolder(home+'/../tmp',[home]));
    const link=home+'/alias';fs.symlinkSync(home,link);
    await assert.rejects(validateFolder(link,[]));
    await validateFolder(home,[]);
});
test('내장 수신기 · 전송 중단, 새 인스턴스에서 복원과 취소',async t=>{
    const home=tmp(t);
    const first=new Transfer(),next=new Transfer();
    const pause=await first.run(engine,home,'draft','install',()=>first.interrupt());
    assert.equal(pause.rows[0].status,'paused');
    assert(pause.rows[0].done>0);
    const again=await next.run(engine,home,'draft','status',()=>{});
    assert.deepEqual(again.rows,pause.rows);
    const end=await next.run(engine,home,'draft','resume',row=>{
        assert(row.done>pause.rows[0].done);
        next.interrupt(true);
    });
    assert.equal(end.rows[0].status,'empty');
    assert.equal(next.busy,false);
});
test('설치 안내와 모델 관리 · 시뮬레이션, 잔여 시간, 폴더 오류와 복구',t=>{
    const w=new JSDOM(html({cspSource:'webview:',asWebviewUri:u=>'file:'+u.path},{path:'/qa',with:x=>x}),{runScripts:'outside-only'}).window;
    t.after(()=>w.close());
    const d=w.document,posts=[],by=s=>d.querySelector(s);
    w.acquireVsCodeApi=()=>({postMessage:v=>posts.push(v)});
    w.eval(fs.readFileSync(path.join(__dirname,'../dist/chat.js'),'utf8'));
    const send=data=>w.dispatchEvent(new w.MessageEvent('message',{data}));
    const header={type:'header',connected:true,current:{},files:[],model:{provider:'mock'},busy:false};
    send(header);
    assert.equal(by('#firstSteps').hidden,false);assert.match(by('#source').textContent,/시뮬레이션/);
    assert.match(by('#executionState').textContent,/모의 실행 잠금/);
    assert.match(by('#manager').textContent,/배포된 모델 없음/);
    by('#firstSteps button').click();assert.equal(posts.at(-1).name,'introDone');
    send({...header,introduced:true});assert(by('#firstSteps').hidden);
    by('#manage').click();assert.equal(posts.at(-1).action,'status');assert(!by('#manager').hidden);
    const update=(event,extra={})=>send({type:'assets',event,key:'draft',...extra});
    const row={key:'draft',total:4096,required:4096,done:0,status:'empty',sha256:'a'.repeat(64)};
    const data={free:8192,rejected:0,folder:'<img src=x>',rows:[row]};
    update('inventory',data);
    assert(!by('#storage img'));assert.equal(by('#storage').textContent,data.folder);
    assert(by('.tiers button').disabled);
    by('[data-transfer="install"]').click();assert.equal(posts.at(-1).action,'install');
    update('progress',{done:2048,total:4096,eta:2.1});
    assert.equal(by('#meter').position,0.5);assert.match(by('#volume').textContent,/3초/);
    by('[data-transfer="pause"]').click();assert.equal(posts.at(-1).action,'pause');
    update('inventory',{...data,rows:[{...row,status:'paused',done:2048}]});
    assert(!by('[data-transfer="resume"]').hidden);
    update('error',{message:'권한 오류'});assert.match(by('#assetError').textContent,/권한/);
    update('inventory',{...data,free:0});assert(by('[data-transfer="install"]').disabled);
    update('inventory',{...data,rows:[{...row,status:'installed',done:4096,required:0}]});
    assert.match(by('#assetState').textContent,/일치/);assert(!by('[data-transfer="remove"]').hidden);
    by('#closeManager').click();assert(by('#manager').hidden);
    for(const origin of ['시뮬레이션','AI 응답','내장 분석']){
        send({type:'append',message:{role:'agent',text:'출처 검증',origin}});
        assert(by('#thread').lastElementChild.textContent.includes(origin));
    }
});
test('0.18 설정 복원 · 삭제된 저장 폴더 복구와 연결만 초기화',async t=>{
    const home=tmp(t),noop=()=>{},storage=new Map();
    const entry={id:'profile',label:'직접 설정',profile:{name:'gpu'}};
    storage.set('profiles15.project',{entries:[entry],last:'profile'});
    storage.set('sample19',{key:'review',folder:home+'/deleted'});
    storage.set('engine15','/previous');
    let panel;
    const api={DiagnosticSeverity:{},env:{},languages:{createDiagnosticCollection:()=>({clear:noop})},
        window:{createOutputChannel:noop,registerWebviewViewProvider:(_,p)=>panel=p,showWarningMessage:async()=> '초기화',
            onDidChangeActiveTextEditor:noop,onDidChangeTextEditorSelection:noop,onDidChangeWindowState:noop,
            tabGroups:{onDidChangeTabs:noop}},
        workspace:{isTrusted:true,getConfiguration:()=>({inspect:noop}),workspaceFolders:[],registerTextDocumentContentProvider:noop,fs:{createDirectory:async()=>{}},
            createFileSystemWatcher:()=>({onDidChange:noop,onDidCreate:noop,onDidDelete:noop}),onDidChangeTextDocument:noop,
            onDidSaveTextDocument:noop,onDidCloseTextDocument:noop,onDidChangeWorkspaceFolders:noop,onDidChangeConfiguration:noop},
        commands:{registerCommand:noop}};
    const mod=require('node:module'),original=mod._load;
    mod._load=function(name,...rest){return name==='vscode'?api:original.call(this,name,...rest);};
    try{
        require('../dist/extension').activate({subscriptions:[],extension:{packageJSON:require('../package.json')},
            extensionPath:path.dirname(engine),globalStorageUri:{fsPath:home},
            workspaceState:{keys:()=>[...storage.keys()],get:k=>storage.get(k),update:async(k,v)=>storage.set(k,v)}});
    }finally{mod._load=original;}
    const posted=[];
    panel.post=m=>posted.push(m);
    panel.connect=async()=>{};
    await panel.manage('status','draft');
    assert.equal(posted.at(-1).event,'error');
    await panel.manage('default','review');
    assert.equal(posted.at(-1).event,'inventory');
    assert.equal(posted.at(-1).key,'review');
    await panel.command('resetSetup');
    assert.equal(storage.get('engine15'),undefined);
    assert.equal(storage.get('sample19'),undefined);
    assert.deepEqual(storage.get('profiles15.project'),{entries:[entry]});
    panel.dispose();
});
