const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs'),path=require('node:path');
const {Bridge,allowed}=require('../dist/core');
test('전송과 설정의 권한은 Webview에 없음',()=>{
  for(const type of ['transfer','consent','credential','grant','provider'])
    assert.equal(allowed({type,credential:'dummy'}),false);
  assert.equal(allowed({type:'command',name:'credential'}),false);
});
test('실제 stdio 계획과 공급자 교체, 프로젝트와 제안 분리',async t=>{
  const tmp=fs.mkdtempSync('/tmp/qa13-node-');
  process.env.QAGENT_HOME=tmp+'/home';
  for(const name of ['한 글','another']){
    const root=tmp+'/'+name;
    fs.mkdirSync(root);
    fs.writeFileSync(root+'/.qagent-sample','qagent-synthetic-v12\n');
    const src='def inc(x):\n    return x - 1\n';
    fs.writeFileSync(root+'/service.py',src);
    const b=new Bridge(path.resolve(__dirname,'../..'),root,()=>{});
    t.after(()=>b.dispose());
    const call=(op,p)=>b.call(op,p).promise;
    await call('open');
    assert.equal((await call('model')).provider,'offline');
    const q={files:['service.py'],text:'증가 함수 수정'};
    for(const params of [q,{...q,action:'plan',range:[1,2]}]){
      assert.deepEqual((await call('plan',params)).files,q.files);
    }
    assert.equal((await call('versions')).versions.length,0);
    await call('provider',{name:'fixture'});
    const p=await call('propose',{...q,action:'edit'});
    await call('provider',{name:'mock'});
    await assert.rejects(call('diff',{id:p.proposal.id,version:1,path:q.files[0]}));
    const r=await call('ask',q);
    assert.equal(r.links.length,0);assert.equal(r.grounding.status,'확인 불가');
    assert.equal(fs.readFileSync(root+'/service.py','utf8'),src);
    b.dispose();
  }
});
