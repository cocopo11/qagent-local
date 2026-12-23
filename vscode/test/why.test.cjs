const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const {JSDOM}=require('jsdom');
const {Bridge,allowed}=require('../dist/core');
const {html}=require('../dist/view');

test('구현 이유 · 근거와 정답을 접고 원문은 텍스트만 렌더링',()=>{
    const src=html({cspSource:'vscode-webview:',asWebviewUri:u=>'vscode-webview:'+u.path},{path:'/qa',with:x=>x});
    const w=new JSDOM(src,{runScripts:'outside-only'}).window;
    const posts=[],ref='a'.repeat(32);
    w.acquireVsCodeApi=()=>({postMessage:m=>posts.push(m)});
    w.eval(fs.readFileSync(path.join(__dirname,'../dist/chat.js'),'utf8'));
    const attack='<img src=x onerror="alert(1)">';
    const message={role:'why',ref,links:[{ref,label:'x.py:1',enabled:true}],data:{
        target:{path:'x.py',version:'WORKTREE',start:1,end:1,hunk:0,hunks:0},level:'심화',focus:'대안',
        items:[{kind:'inferred',topic:'대안',text:attack,refs:[0]}],links:[{excerpt:attack}],
        budget:{files:['한글 경로/기록.py'],configured:768,actual:400,cost:620,unit:'바이트',context:1024},
        supplement:{simulated:true,warnings:['수치 불일치'],text:'**정적 대조**\n\n```python\n'+attack+'\n```'},
        quiz:[{question:'왜?' ,answer:attack}]}};
    w.dispatchEvent(new w.MessageEvent('message',{data:{type:'append',message}}));
    const d=w.document;
    assert.equal(d.querySelectorAll('.why img').length,0);
    assert.match(d.querySelector('.why').textContent,/설명 출력 설정 768 \/ 요청 400/);
    assert.ok(d.querySelector('.why .code'));
    assert.match(d.querySelector('.why .warning').textContent,/수치 불일치/);
    assert.equal(d.querySelector('.quiz').open,false);
    assert.equal(d.querySelector('.evidence').open,false);
    assert.equal(d.querySelector('.why pre').textContent,attack);
    d.querySelector('.why .actions button').click();
    assert.ok(allowed(posts.at(-1)));
    for(const name of ['apply','grant','command:evil','transfer'])assert.equal(allowed({type:'follow',ref,name}),false);
    w.close();
});

test('브리지 · 선택 범위와 버전 고정, 수정 후 위치 만료',async t=>{
    const base=fs.mkdtempSync('/tmp/qa14-node-');
    const root=base+'/합성 프로젝트';
    fs.mkdirSync(root);
    process.env.QAGENT_HOME=base+'/store';
    const source='def unique(xs):\n    return set(xs)\n';
    fs.writeFileSync(root+'/sample.py',source);
    const b=new Bridge(path.resolve(__dirname,'../..'),root,()=>{});
    t.after(()=>b.dispose());
    const call=(op,p)=>b.call(op,p).promise;
    await call('open');
    const r=await call('why',{path:'sample.py',range:[2,2],level:'advanced'});
    assert.equal(r.target.start,2);
    assert.ok(r.items.some(i=>i.text.includes('중복')));
    const next=await call('why',{follow:r.follow,quiz:true});
    assert.equal(r.revision,next.revision);
    const loc={follow:r.follow,index:0};
    assert.equal((await call('whyLocate',loc)).body,source);
    fs.appendFileSync(root+'/sample.py','# 새 버전\n');
    await assert.rejects(call('whyLocate',loc));
    assert.equal((await call('versions')).versions.length,0);
});
