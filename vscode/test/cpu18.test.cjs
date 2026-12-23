const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require('jsdom');
const {executionEnv,hash}=require('../dist/core');
const {receiveVerified}=require('../dist/transfer');
const {html}=require('../dist/view');

test('CPU 모드는 모델 허용 설정보다 우선',()=>{
    const e=executionEnv({QAGENT_CPU_ONLY:'1',QAGENT_ALLOW_MODEL_EXECUTION:'1',QAGENT_DISABLE_MODEL_EXECUTION:'0'});
    assert.deepEqual([e.QAGENT_DISABLE_MODEL_EXECUTION,e.QAGENT_ALLOW_MODEL_EXECUTION,e.QAGENT_CPU_ONLY,e.CUDA_VISIBLE_DEVICES,e.NVIDIA_VISIBLE_DEVICES],['1','0','1','','void']);
});
test('로컬 바이트로 진행률, 중단, 오염, 초과, 취소와 폐기 확인',async()=>{
    async function* source(){yield Buffer.from('abc');yield Buffer.from('de');}
    const log=[],discarded=[],sink={write:async()=>{},discard:async()=>discarded.push(1)};
    const ac=new AbortController();
    const run=(size=5,sha256=hash('abcde'))=>receiveVerified(source(),sink,{size,sha256},n=>log.push(n),ac.signal);
    assert.equal(await run(),5);
    assert.deepEqual(log,[0,3,5]);assert.equal(discarded.length,0);
    await assert.rejects(run(4),/초과/);
    await assert.rejects(run(6),/중단/);
    await assert.rejects(run(5,hash('12345')),/무결성/);
    ac.abort();await assert.rejects(run(),/취소/);
    assert.equal(discarded.length,4);
});
test('시뮬레이션 안내, 코드 원문 복사, 보류와 확정, 취소와 만료',async()=>{
    const w=new JSDOM(html({cspSource:'vscode-webview:',asWebviewUri:u=>'file:'+u.path},{path:'/qa',with:x=>x}),{runScripts:'outside-only'}).window;
    const d=w.document,posts=[],by=s=>d.querySelector(s);
    w.acquireVsCodeApi=()=>({postMessage:v=>posts.push(v)});
    w.eval(fs.readFileSync(path.join(__dirname,'../dist/chat.js'),'utf8'));
    const emit=data=>w.dispatchEvent(new w.MessageEvent('message',{data}));
    emit({type:'header',connected:true,current:{},files:[],model:{fixture:true,execution_allowed:false},busy:true});
    assert.match(by('#source').textContent,/시뮬레이션/);
    by('#stop').click();assert.equal(posts.at(-1).name,'cancel');
    const raw='print("<img>")';
    let copied;
    w.navigator.clipboard={writeText:async t=>copied=t};
    const links=['verified','held'].map(judgment=>({enabled:true,label:'x.py',finding:{judgment,severity:'Major',summary:'반환값',proof:{version:'WORKTREE'}}}));
    emit({type:'append',message:{role:'agent',text:'```py\n'+raw+'\n```',links}});
    assert.match(by('.held .badge').textContent,/추가 확인/);
    assert.match(by('.Major .badge').textContent,/위반 확인/);
    assert.doesNotMatch(by('.held').textContent,/수정 제안/);
    by('.code [aria-pressed]').click();by('.code .head button:last-child').click();
    assert.equal(copied,raw+'\n');assert.equal(by('pre.wrap').textContent,copied);
    emit({type:'stale'});assert.equal(by('.Major .ref').disabled,true);
    w.close();
});
