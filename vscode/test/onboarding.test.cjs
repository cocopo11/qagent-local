const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require('jsdom');
const {html}=require('../dist/view');
const {lesson,hostGuide}=require('../dist/tour');
const {recommended}=require('../dist/profiles');
const {allowed}=require('../dist/core');

test('빈 창 · 모델 없이 기본 선택, 세 가지 경로와 설치 진행',t=>{
    const w=new JSDOM(html({cspSource:'webview:',asWebviewUri:u=>'file:'+u.path},{path:'/qa',with:x=>x}),{runScripts:'outside-only'}).window;
    t.after(()=>w.close());
    const d=w.document,posts=[],by=s=>d.querySelector(s);
    w.acquireVsCodeApi=()=>({postMessage:v=>posts.push(v)});
    w.eval(fs.readFileSync(path.join(__dirname,'../dist/chat.js'),'utf8'));
    const send=data=>w.dispatchEvent(new w.MessageEvent('message',{data}));
    const header={type:'header',connected:false,current:{},files:[],model:{},busy:false};
    send(header);
    assert.equal(by('#mode').value,'why');
    for(const s of ['모델 없이 바로 시작','내 컴퓨터에서 AI 실행','기존 모델 연결'])assert(by('#firstSteps').textContent.includes(s));
    by('#firstSteps [data-cmd=sampleOpen]').click();
    assert.equal(posts.at(-1).name,'sampleOpen');assert(allowed(posts.at(-1)));
    send({...header,connected:true,model:{provider:'offline',execution_allowed:false}});
    by('#mode').value='review';by('#mode').dispatchEvent(new w.Event('change'));
    assert(!by('#needModel').hidden);by('#send').click();assert(!by('#manager').hidden);
    assert(!posts.some(p=>p.type==='submit'));
    by('#closeManager').click();
    send({type:'installProgress',label:'GGUF',done:1,total:4,rate:null,eta:null});
    assert(!by('#download').hidden);assert.doesNotMatch(by('#downloadInfo').textContent,/초/);
    send({type:'installProgress',label:'GGUF',done:2,total:4,rate:1,eta:2});
    assert.match(by('#downloadInfo').textContent,/2초/);assert.equal(by('#downloadMeter').position,.5);
    by('#pauseDownload').click();assert.equal(posts.at(-1).name,'cancel');
    send({type:'end'});assert(by('#download').hidden);
    for(const name of ['enableExecution','approve','runtimeInstall','grant'])assert(!allowed({type:'command',name}));
    assert.match(hostGuide('win32'),/WSL/);assert.equal(hostGuide('linux','wsl'),'');
});
test('내장 엔진 실측 · 임시 예제 계산과 호출, 변경 전후',async()=>{
    const results=[];
    for(const step of ['sampleOpen','sampleCalls','sampleChange']){
        const row=await lesson(path.resolve(__dirname,'../engine'),step);
        assert(row.items.some(i=>i.topic==='입력 추적'));
        if(step!=='sampleOpen'){
            assert(row.items.some(i=>i.topic==='호출 흐름'&&i.text.includes('reserve')));
            for(const file of ['batch.py','접수.py','ledger.py'])assert(row.links.some(l=>l.path===file));
        }
        results.push(row.calculated);
    }
    assert.deepEqual(results,[5,2,3]);
});
test('추천은 검증된 구성만 · GPU 없음, 공유 라이브러리 누락, 다른 파일은 수동',()=>{
    const gguf={version:'r',source:'s',sha256:'a',shards:[{sha256:'b'}]};
    const row={cache:gguf,repo:'s',revision:'r',model:'Qwen4-35B-A3B-UD-Q4_K_XL',files:[gguf,...gguf.shards]};
    const runtime={binary:{path:'llama-server'},compatible:true};
    const h={gpu:'RTX 5090',available:13000,free:29000,offload:99};
    const entry=recommended(row,h,runtime);
    assert.equal(entry.profile.length,16384);assert.equal(entry.profile.offload,99);
    assert(entry.profile.schema&&entry.profile.stream);
    assert.equal(recommended(row,{...h,gpu:null},runtime),undefined);
    assert.equal(recommended(row,h,{...runtime,compatible:false}),undefined);
    assert.equal(recommended({...row,revision:'other'},h,runtime),undefined);
});
test('보유 파일과 기본 로컬 서버 · 설정 입력 및 선택 수, 실행 없음',async t=>{
    const {configure}=require('../dist/profiles');
    const home=fs.mkdtempSync('/tmp/qagent-profiles-');
    t.after(()=>fs.rmSync(home,{recursive:true,force:true}));
    const files=['llama-server','sample.gguf'].map(n=>path.join(home,n));
    for(const f of files)fs.writeFileSync(f,'placeholder',{mode:0o700});
    const mod=require('node:module'),original=mod._load;
    let inputs=0,choices=0,manual=0;
    const window={
        showOpenDialog:async()=>{choices++;return [{scheme:'file',fsPath:files.shift()}];},
        showInputBox:async o=>{
            inputs++;
            if(o.value)return o.value;
            manual++;
            const v=o.title.includes('SHA-256')?'b'.repeat(64):'sample';
            if(o.validateInput)assert.equal(o.validateInput(v),undefined);
            return v;
        },
        showQuickPick:async (a,o)=>{choices++;return o.canPickMany?a:a[0];},
        showInformationMessage:async(_,flags,yes)=>{if(flags?.modal)choices++;return yes;}
    };
    mod._load=function(name,...args){return name==='vscode'?{window}:original.call(this,name,...args);};
    try{
        const local=await configure('compatible',home+'/src');
        assert.equal(local.profile.endpoint,'http://127.0.0.1:8080/v1/chat/completions');
        assert.deepEqual([inputs,choices,manual],[2,2,0]);
        inputs=choices=manual=0;
        const owned=await configure('gpu',home+'/src');
        assert.equal(owned.assets.gguf.sha256,'b'.repeat(64));
        assert.equal(owned.assets.gguf.source,'sample');
        assert.equal(owned.profile.offload,1);
        assert.deepEqual([inputs,choices,manual],[13,5,4]);
    }finally{mod._load=original;}
});
