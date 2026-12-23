const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os');
const {Bridge,relative,safePath,toWSL,allowed,same,hash,patchDestination}=require('../dist/core');
const {html}=require('../dist/view');
const {JSDOM}=require('jsdom');
test('URI · 공백, 한글, 대소문자, 경로 탈출',()=>{
    assert.equal(toWSL('D:\\한 글\\p'),'/mnt/d/한 글/p');
    assert.equal(relative('/tmp/a','/tmp/a/한 글.py'),'한 글.py');
    for(const p of ['/tmp/b','/tmp/A/file','/tmp/ab/foo','/tmp/a/../a/abc','/tmp/a/.'])assert.equal(relative('/tmp/a',p),undefined);
    for(const p of ['','/abs','../x','a/./x','command:x','https://example.org','a\\\\b','bad\nx','a//b','a\u202eb'])assert(!safePath(p));
});
test('패치 내보내기 · 경로 대소문자, 중첩 폴더와 잘못된 이름 차단',()=>{
    for(const file of ['/mnt/d/APP/f.patch','/mnt/d/app/nested/x.patch','/mnt/d/app/a:b.patch',
        '/mnt/d/other/../app/a.patch','/tmp/x.txt','/tmp/x:y.patch','p.patch']){
        assert.equal(patchDestination('/mnt/d/app',file),false,file);
    }
    assert.ok(patchDestination('/mnt/d/app','/mnt/d/app2/새 변경.patch'));
});
test('Webview는 서버 승인, 셸, URL, 허용 목록 밖의 명령을 전송할 수 없음',()=>{
    for(const m of [{type:'grant'},{type:'approve'},{type:'command',name:'apply'},{type:'open',path:'file:///etc'},{type:'submit',mode:'shell',text:'x'},
        {type:'action',label:'P001 v1',name:'apply',path:'../../outside'},null,[]])assert.equal(allowed(m),false);
    assert.ok(allowed({type:'action',name:'apply',label:'P001 v1'}));
    assert.ok(allowed({type:'submit',text:'설명',mode:'ask'}));
});
test('문서 변경과 사용자 미저장 상태를 구분',()=>{
    const doc={version:1,dirty:false,uri:'file:///p/x.py',body:hash('abc')};
    const snap=patch=>new Map([['x.py',{...doc,...patch}]]);
    same(snap(),snap(),['x.py']);
    for(const patch of [{version:2},{dirty:true},{uri:'file:///p/X.py'},{body:hash('def')}]){
        assert.throws(()=>same(snap(),snap(patch),['x.py']));
    }
    assert.throws(()=>same(snap(),new Map(),['x.py']));
});
test('확장 manifest · 신뢰, 원격 작업 공간, 전역 설정 비의존',()=>{
    const m=require('../package.json');
    assert.deepEqual(m.extensionKind,['workspace']);
    assert.equal(m.capabilities.untrustedWorkspaces.supported,false);
    assert.equal(m.contributes.configuration.properties['qagentLocal.saveHistory'].default,false);
    assert.equal(m.contributes.configuration.properties['qagentLocal.engineRoot'].scope,'machine');
    assert.equal(new Set(m.contributes.commands.map(c=>c.command)).size,m.contributes.commands.length);
});
function mock(){
    const src=html({cspSource:'vscode-webview:',asWebviewUri:uri=>'vscode-webview:'+uri.path},{path:'/qa',with:x=>x});
    const dom=new JSDOM(src,{runScripts:'outside-only'});
    const calls=[],w=dom.window;
    w.acquireVsCodeApi=()=>({postMessage:m=>calls.push(m)});
    w.eval(fs.readFileSync(path.join(__dirname,'../dist/chat.js'),'utf8'));
    const receive=data=>w.dispatchEvent(new w.MessageEvent('message',{data}));
    return {w,d:w.document,receive,calls,src};
}
test('모의 Webview · CSP와 모델 문자열을 텍스트로 렌더링',()=>{
    const {d,receive,src}=mock();
    assert(src.includes("default-src 'none'"));
    assert.equal(d.querySelectorAll('script[nonce]').length,1);
    receive({type:'append',message:{role:'agent',text:'<img src=x onerror="alert(1)"> [x](command:evil)\n```python\ndef f(): return 1\n```'}});
    assert.equal(d.querySelectorAll('img,a').length,0);
    assert.match(d.querySelector('#thread').textContent,/onerror/);
    assert.equal(d.querySelectorAll('pre .keyword').length,2);
});
test('모의 Webview · 스트리밍, 전송, 중단과 패치 모드',()=>{
    const {d,receive,calls}=mock();
    receive({type:'header',connected:true,model:{},current:{},files:[],mode:'patch'});
    d.querySelector('#text').value='설명';
    d.querySelector('#send').click();
    assert.equal(calls.at(-1).type,'submit');
    for(const text of ['코','드']) receive({type:'delta',text});
    assert.equal(d.querySelector('#draft').textContent,'코드');
    d.querySelector('#stop').click();
    assert.equal(calls.at(-1).name,'cancel');
    receive({type:'append',message:{role:'proposal',mode:'patch',proposal:{label:'P001 v1',files:[],warnings:[],version:1}}});
    const panel=d.querySelector('.proposal').textContent;
    assert(!panel.includes('전체 적용'));assert(panel.includes('패치 내보내기'));
});
test('실제 Node ↔ Python stdio 요청과 두 프로젝트 분리',async t=>{
    const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'qa11-node-'));
    process.env.QAGENT_HOME=path.join(tmp,'home');
    const base=path.resolve(__dirname,'../..');
    for(const name of ['한 글','other']){
        const root=path.join(tmp,name);
        fs.mkdirSync(root);fs.writeFileSync(path.join(root,name+'.py'),'def inc(x): return x+1\n');
        const b=new Bridge(base,root,()=>{});
        t.after(()=>b.dispose());
        const events=[];
        const row=await b.call('open',{},e=>events.push(e)).promise;
        assert.equal(row.mode,'ext4');
        assert.ok(events.every(e=>e.session===b.session&&e.project===hash(root)));
        assert.deepEqual((await b.call('files').promise).files,[name+'.py']);
        await assert.rejects(b.call('approve',{}).promise);
        assert.throws(()=>b.approve({request:'untrusted'}));
        b.dispose();
    }
});
