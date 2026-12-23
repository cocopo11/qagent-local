const {test}=require('node:test');
const assert=require('node:assert/strict');
const {mkdtempSync,writeFileSync,symlinkSync,mkdirSync}=require('node:fs');
const {join,resolve}=require('node:path');
const {tmpdir}=require('node:os');
const {executionEnv,bufferTarget,same,hash,id,allowed,Bridge}=require('../dist/core');
const {installation}=require('../dist/install');

const v={label:'P001 v1',id:'P001',version:1,files:[{path:'계산 예제.py',before:hash('x')}]};
const doc={uri:'file:///test/계산%20예제.py',body:hash('x'),version:1,instance:id(),eol:'LF',dirty:false};
const snap=(edit={})=>new Map([[v.files[0].path,{...doc,...edit}],['other.py',{...doc,dirty:true}]]);
test('명시적 실행 잠금과 모의 검증은 호스트 허용보다 우선',()=>{
    for(const env of [{},{QAGENT_DISABLE_MODEL_EXECUTION:'1',QAGENT_ALLOW_MODEL_EXECUTION:'1'},
        {QAGENT_DISABLE_MODEL_EXECUTION:'no',QAGENT_ALLOW_MODEL_EXECUTION:'1'},{QAGENT_DEV_FIXTURE:'1',QAGENT_ALLOW_MODEL_EXECUTION:'1'}]){
        const state=executionEnv(env);
        assert.equal(state.QAGENT_DISABLE_MODEL_EXECUTION,'1');assert.equal(state.CUDA_VISIBLE_DEVICES,'');
        assert.equal(state.QAGENT_ALLOW_MODEL_EXECUTION,'0');
    }
});
test('버퍼 적용 · 단일 Python, 확인한 Diff와 저장된 원문',()=>{
    assert.equal(bufferTarget(v,snap(),'off',true).body,hash('x'));
    for(const files of [[],[...v.files,...v.files],[{...v.files[0],before:null}],[{...v.files[0],path:'x.js'}]]){
        assert.throws(()=>bufferTarget({...v,files},snap(),'off',true));
    }
    assert.throws(()=>bufferTarget(v,snap(),'off',false));
    assert.throws(()=>bufferTarget(v,snap({dirty:true}),'off',true));
    assert.throws(()=>bufferTarget(v,new Map(),'off',true));
});
test('자동 저장이 꺼져 있다고 확인되지 않으면 차단',()=>{
    for(const auto of ['afterDelay','onFocusChange','onWindowChange','unknown',undefined])
        assert.throws(()=>bufferTarget(v,snap(),auto,true));
});
test('닫고 다시 연 문서, URI·버전·내용·개행 변경 차단, 무관한 dirty 허용',()=>{
    const targets=[v.files[0].path];
    same(snap(),snap(),targets);
    for(const change of [{dirty:true},{instance:id()},{uri:'file:///x'},{version:2},{body:'m'},{eol:'CRLF'}])
        assert.throws(()=>same(snap(),snap(change),targets));
});
test('Webview에 buffer 승인 권한이 없음',()=>{
    for(const type of ['buffer','approve','grant','commit','edit','save','undo'])
        assert.equal(allowed({type,label:v.label}),false);
    assert.ok(allowed({type:'action',name:'buffer',label:v.label}));
});
test('엔진 탐색은 명시한 폴더 하나만 확인하고 링크와 미구성 폴더 거절',async()=>{
    const base=resolve(__dirname,'../..'),config=await installation(base);
    assert.equal(config.engine,base);
    const t=mkdtempSync(join(tmpdir(),'qa12-check-'));
    symlinkSync(base,join(t,'alias'),'dir');
    await assert.rejects(installation(join(t,'alias')));
    await assert.rejects(installation(t));
    await assert.rejects(installation('..'));
    await assert.rejects(installation(''));
});
test('두 합성 프로젝트 재연결과 이전 세션 승인 만료 · 모델 소켓 없이 동작',async t=>{
    const tmp=mkdtempSync(join(tmpdir(),'qa12-reconnect-'));
    process.env.QAGENT_HOME=tmp+'/cache';
    const sessions=new Set();
    for(const name of ['첫 프로젝트','둘째','첫 프로젝트']){
        const root=join(tmp,name);
        mkdirSync(root,{recursive:true});writeFileSync(join(root,'app.py'),'def add(x): return x+1\n');
        const b=new Bridge(resolve(__dirname,'../..'),root,()=>{});
        t.after(()=>b.dispose());
        const r=await b.call('open').promise;
        assert.equal(r.root,root);
        const state=await b.call('model').promise;
        assert.equal(state.execution_allowed,false);assert.equal(state.gpu,null);
        assert.equal((await b.call('search',{text:'add'}).promise).links.length,1);
        assert.equal((await b.call('versions').promise).versions.length,0);
        sessions.add(b.session);b.dispose();
        assert.throws(()=>b.approve({request:id(),binding:{}}));
    }
    assert.equal(sessions.size,3);
});

test('엔진 입력 단절은 대기 요청과 승인 권한을 종료하고 새 세션에서 검색을 복구',async t=>{
    const dir=mkdtempSync(join(tmpdir(),'qa12-lost-'));
    const root=join(dir,'project');mkdirSync(root);
    process.env.QAGENT_HOME=join(dir,'state');
    writeFileSync(join(root,'index.py'),'def lost(): return 1\n');
    let closed;
    const signal=new Promise(r=>{closed=r;});
    const b=new Bridge(resolve(__dirname,'../..'),root,closed);
    t.after(()=>b.dispose());
    await b.call('open').promise;
    b.child.stdin.end();
    let timer;
    try {
        await Promise.race([signal,new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('연결 만료 시간 초과')),7000);})]);
    } finally {clearTimeout(timer);}
    await assert.rejects(b.call('status').promise);
    assert.throws(()=>b.approve({request:id(),binding:{}}));
    const other=new Bridge(resolve(__dirname,'../..'),root,()=>{});
    t.after(()=>other.dispose());
    await other.call('open').promise;
    assert.notEqual(other.session,b.session);
    assert.equal((await other.call('search',{text:'lost'}).promise).links.length,1);
});
