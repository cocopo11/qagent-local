const test=require('node:test'),assert=require('node:assert/strict');
const fs=require('node:fs/promises'),path=require('node:path');
const {installation,supported}=require('../dist/install');
const {store,restored,checkAsset}=require('../dist/profiles');
async function temp(t){
 const dir=await fs.mkdtemp('/tmp/qa15-');
 t.after(()=>fs.rm(dir,{recursive:true,force:true}));return dir;
}
test('내장 엔진 누락, 변조, 추가 파일과 링크 차단',async t=>{
 const dest=path.join(await temp(t),'한글 경로');
 await fs.cp(path.join(__dirname,'../engine'),dest,{recursive:true});
 assert.ok((await installation(dest,true)).builtin);
 const file=dest+'/agent/why.py',data=await fs.readFile(file);
 await fs.appendFile(file,'#');await assert.rejects(installation(dest,true));
 await fs.unlink(file);await assert.rejects(installation(dest,true));
 await fs.writeFile(file,data);await fs.symlink(file,dest+'/extra.py');
 await assert.rejects(installation(dest,true));
 await fs.unlink(dest+'/extra.py');await fs.appendFile(dest+'/manifest.json',' ');
 await assert.rejects(installation(dest,true));
});
test('시스템 Python 경계',()=>{
 for(const s of ['3.10','3.11','3.14'])assert.equal(supported('/usr/bin/python'+s),false);
 assert.equal(supported('/tmp/python3.12'),false);
 for(const s of ['3.12','3.13'])assert.equal(supported('/usr/bin/python'+s),true);
});
test('프로필 수정, 분리, 복원, 삭제',()=>{
 const a={entries:[]},b={entries:[]},entry={id:'x',label:'개인',profile:{name:'compatible'}};
 let c=store(a,entry);assert.equal(restored(b),undefined);
 assert.throws(()=>store(c,{...entry,id:'y'}));
 c=store(c,{...entry,label:'테스트'});
 assert.equal(restored(JSON.parse(JSON.stringify(c))).label,'테스트');
 assert.equal(restored(store(c,entry,true)),undefined);
 assert.equal(restored(store(a,{...entry,profile:{name:'mock'}})),undefined);
});
test('가상 파일의 경로만 확인',async t=>{
 const dir=await temp(t),file=dir+'/empty.gguf';
 await fs.writeFile(file,'');
 await checkAsset(file,'gguf',dir+'/project');
 await assert.rejects(checkAsset(file,'gguf',dir));
 await fs.symlink(file,dir+'/alias.gguf');
 await assert.rejects(checkAsset(dir+'/alias.gguf','adapter',dir+'/project'));
});
test('분할 모델은 첫 조각에서만 전체 목록 생성',()=>{
 const {splitPaths}=require('../dist/profiles');
 assert.deepEqual(splitPaths('/x/m.gguf'),['/x/m.gguf']);
 assert.deepEqual(splitPaths('/x/m-00001-of-00002.gguf'),['/x/m-00001-of-00002.gguf','/x/m-00002-of-00002.gguf']);
 for(const name of ['x-1-of-2.gguf','x-00002-of-00002.gguf','x-00001-of-00000.gguf'])assert.throws(()=>splitPaths(name));
});
