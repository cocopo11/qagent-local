const test=require('node:test'),assert=require('node:assert/strict');
const core=require('../dist/core'),pkg=require('../package.json');
require('../dist/tour'); // Load the isolated example bridge before mocking workspace sessions.
const allow=(env,inspect)=>core.executionEnv(env,core.userPermission(inspect)).QAGENT_ALLOW_MODEL_EXECUTION;

test('전역 설정만 사용 · 작업 공간, 언어, Webview 권한 위조 거부',()=>{
    const option=pkg.contributes.configuration.properties['qagentLocal.allowModelExecution'];
    assert.equal(option.default,false);
    assert.equal(option.scope,'machine');
    const spoof={defaultValue:true,workspaceValue:true,workspaceFolderValue:true,globalLanguageValue:true};
    assert.equal(allow({},spoof),'0');
    assert.equal(allow({},{...spoof,globalValue:true}),'1');
    for(const value of [false,1,'true',{},null])assert.equal(allow({},{...spoof,globalValue:value}),'0');
    for(const name of ['enableExecution','disableExecution','allowModelExecution']){
        assert(!core.allowed({type:'command',name}));
        assert(!core.allowed({type:'asset',key:'draft',action:name}));
    }
});
test('기존 명시적 환경 허용 호환 · 사용자 차단, CPU 및 모의 잠금 우선',()=>{
    const legacy={QAGENT_ALLOW_MODEL_EXECUTION:'1'};
    assert.equal(allow(legacy),'1');
    assert.equal(allow(legacy,{globalValue:false}),'0');
    for(const lock of [{QAGENT_CPU_ONLY:'1'},{QAGENT_DISABLE_MODEL_EXECUTION:'1'},
        {QAGENT_ALLOW_MODEL_EXECUTION:'0'},{QAGENT_DEV_FIXTURE:'1'},{QAGENT_ALLOW_MODEL_EXECUTION:'yes'}]){
        const env=core.executionEnv({...legacy,...lock},true);
        assert.deepEqual([env.QAGENT_ALLOW_MODEL_EXECUTION,env.CUDA_VISIBLE_DEVICES,env.NVIDIA_VISIBLE_DEVICES],['0','','void']);
    }
});
function host(){
    const noop=()=>{},calls=[],writes=[],buttons=new Map(),warnings=[];
    let panel,change,globalValue;
    const mock={env:{QAGENT_CPU_ONLY:'1'},answer:'거절',writes,calls,warnings,buttons};
    const workspace={isTrusted:true,workspaceFolders:[],registerTextDocumentContentProvider:noop,
        createFileSystemWatcher:()=>({onDidChange:noop,onDidCreate:noop,onDidDelete:noop}),onDidChangeTextDocument:noop,
        onDidSaveTextDocument:noop,onDidCloseTextDocument:noop,onDidChangeWorkspaceFolders:noop,onDidChangeConfiguration:f=>change=f,
        openTextDocument:async x=>x,getConfiguration:()=>({
            inspect:()=>({workspaceValue:true,globalValue}),
            update:async(k,v,target)=>{writes.push([k,v,target]);globalValue=v;change({affectsConfiguration:q=>q==='qagentLocal.'+k});}
        })};
    const api={workspace,DiagnosticSeverity:{},ConfigurationTarget:{Global:1},Uri:class {},env:{},
        languages:{createDiagnosticCollection:()=>({clear:noop})},
        window:{createOutputChannel:noop,registerWebviewViewProvider:(_,p)=>panel=p,showTextDocument:noop,
            showWarningMessage:async(...args)=>{warnings.push(args);return mock.answer;},showInformationMessage:noop,
            onDidChangeActiveTextEditor:noop,onDidChangeTextEditorSelection:noop,onDidChangeWindowState:noop,
            tabGroups:{onDidChangeTabs:noop}},commands:{registerCommand:(k,f)=>buttons.set(k,f)}};
    const mod=require('node:module'),original=mod._load;
    // Exercise a native dialog in memory. No child may inherit the test object's permissions.
    mod._load=function(name,...rest){
        if(name==='vscode')return api;
        if(name==='./core')return {...core,Bridge:class {constructor(){throw Error('금지');}},
            executionEnv:(_,v)=>core.executionEnv(mock.env,v)};
        return original.call(this,name,...rest);
    };
    try{
        delete require.cache[require.resolve('../dist/extension')];
        require('../dist/extension').activate({subscriptions:[],extensionPath:require('node:path').resolve(__dirname,'..'),extension:{packageJSON:pkg},
            workspaceState:{get:noop},secrets:{get:async()=>undefined}});
    }finally{mod._load=original;}
    panel.render=noop;
    panel.preview=()=> 'preview';
    mock.connect=()=>{
        const b={cancel:()=>calls.push('cancel'),dispose:()=>calls.push('dispose'),consent:()=>calls.push('once')};
        panel.active='r';panel.client=b;panel.model={execution_allowed:true,endpoint:'test',model:'local'};
        return b;
    };
    return Object.assign(mock,{panel,workspace,api});
}
test('팔레트 허용에는 신뢰와 네이티브 확인 필요 · 차단 시 취소 및 연결 폐기',async()=>{
    const h=host();
    const enable=()=>h.panel.command('enableExecution');
    await assert.rejects(enable(),/잠금/);
    h.env={};h.workspace.isTrusted=false;await assert.rejects(enable(),/신뢰/);
    h.workspace.isTrusted=true;await enable();
    assert.equal(h.warnings[0][1].modal,true);assert.equal(h.writes.length,0);
    h.answer='실행 허용';await h.buttons.get('qagentLocal.enableExecution')();
    h.connect();await h.buttons.get('qagentLocal.disableExecution')();
    assert.deepEqual(h.writes,[['allowModelExecution',true,1],['allowModelExecution',false,1]]);
    assert.deepEqual(h.calls,['cancel','dispose']);
    assert.equal(h.panel.client,undefined);
});
test('실행 허용과 별개로 전송마다 본문, 대상, 일회 동의 및 세션을 확인',async()=>{
    const h=host(),e={request:'r',preview:'{}',binding:{target:'test',model:'local',digest:core.hash('{}')}};
    h.env={};h.answer='실행 허용';await h.panel.command('enableExecution');
    const b=h.connect();
    h.answer='한 번 전송';await h.panel.transfer(e,b);
    h.answer='거절';await h.panel.transfer(e,b);
    assert.deepEqual(h.calls,['once','cancel']);assert.equal(h.warnings.length,3);
    for(const delta of [{target:'other'},{simulated:true},{digest:'bad'}])
        await assert.rejects(h.panel.transfer({...e,binding:{...e.binding,...delta}},b));
    h.answer='한 번 전송';h.panel.ctx.secrets.get=async()=>{await h.panel.command('disableExecution');};
    await h.panel.transfer(e,b);
    assert.equal(h.calls.filter(x=>x==='once').length,1);
    await assert.rejects(h.panel.transfer(e,b));
});

test('로컬 실행 승인은 같은 작업과 구성에만 사용하고 철회 시 폐기한다',async()=>{
    const h=host();
    h.env={};h.answer='실행 허용';await h.panel.command('enableExecution');
    const b=h.connect();
    b.confirmLocal=()=>h.calls.push('approved-local');
    h.panel.installInfo={builtin:true};
    const params={action:'start',config:{binary:{path:'example',sha256:'a'.repeat(64)},
        gguf:{path:'sample',sha256:'b'.repeat(64)},profile:{model:'demo',length:8192,offload:1}}};
    const e={request:'r',binding:{op:'localAction'}};
    h.answer='거절';await h.panel.localConsent(e,b,params);
    h.answer='관리 서버 시작';await h.panel.localConsent(e,b,params);
    assert.deepEqual(h.calls,['cancel','approved-local']);
    h.workspace.isTrusted=false;
    await assert.rejects(h.panel.localConsent(e,b,params));
    assert.equal(h.calls.length,2);
});
test('웹뷰의 직접 실행·승인·임의 배포 명세 거부와 일회 승인 바인딩',()=>{
    for(const type of ['localApproval','localAction','catalogAction','download'])
        assert(!core.allowed({type,action:'start',path:'/tmp/test'}));
    const sent=[];
    const bridge={pending:new Map([['rid',{op:'localAction'}]]),cancelling:new Set(),
        session:'s',project:'p',child:{stdio:{3:{write:x=>sent.push(x)}}}};
    const params={action:'start',config:{model:'test'}};
    const preview=JSON.stringify(params);
    const e={event:'localApproval',session:'s',project:'p',request:'rid',preview,
        binding:{request:'rid',session:'s',project:'p',op:'localAction',digest:core.hash(preview)}};
    const grant=x=>core.Bridge.prototype.confirmLocal.call(bridge,e,x);
    assert.throws(()=>grant({...params,action:'restart'}));
    grant(params);
    bridge.cancelling.add('rid');assert.throws(()=>grant(params));
    assert.equal(sent.length,1);
});
test('빈 창에서 예제 승인 한 번, 입력 없이 계산과 다중 호출, 읽기 전용 비교',async()=>{
    const {panel,api}=host(),sent=[],actions=[];
    panel.view={visible:true};
    panel.post=m=>sent.push(m);
    api.window.showInformationMessage=async(_,flags,label)=>{
        assert(flags.modal);actions.push(label);return label;
    };
    api.window.showTextDocument=async(doc,options)=>assert(options.preview&&options.preserveFocus);
    api.commands.executeCommand=async name=>actions.push(name);
    for(const step of ['sampleOpen','sampleCalls','sampleChange']){
        await panel.command(step);
        assert.equal(sent.at(-1).message.role,'tour');
        assert.equal(sent.at(-1).message.step,step);
        assert(sent.at(-1).message.items.some(i=>i.topic==='입력 추적'));
    }
    assert.deepEqual(actions,['예제 열기','vscode.diff']);
    assert.equal(panel.client,undefined);
});
test('호스트 종료 · 해제된 진단과 Webview에 접근하지 않고 세션을 한 번만 종료',()=>{
    const h=host(),panel=h.panel;
    h.connect();
    panel.diagnostics.clear=()=>assert.fail('diagnostics already disposed');
    panel.render=()=>assert.fail('Webview already disposed');
    panel.dispose();panel.dispose();
    assert.deepEqual(h.calls,['dispose']);
    assert.equal(panel.client,undefined);
});
