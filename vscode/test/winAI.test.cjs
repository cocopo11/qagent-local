const test=require('node:test'),assert=require('node:assert/strict');
const {EventEmitter}=require('node:events');
const {PassThrough}=require('node:stream');
const {createHash}=require('node:crypto');
const {ModelPipe,checkResult}=require('../dist/winModel');
const {executionEnv}=require('../dist/execution');
const {Native,gpuPermitted,storeTask}=require('../dist/winHost');

function mockChild(){
    const p=Object.assign(new EventEmitter(),{stdin:new PassThrough(),stdout:new PassThrough(),stderr:new PassThrough(),
        exitCode:null,killed:false,kill(){this.killed=true;}});
    return p;
}
test('pipe is sequential, handles fragmented data and aborts the owned coordinator',async()=>{
    const p=mockChild();
    let closed=0;
    const pipe=new ModelPipe(p,()=>{},()=>closed++);
    const first=pipe.request({message:'가'});
    await assert.rejects(pipe.request({}));
    p.stdout.write('{"answer":');p.stdout.write('"한글"}\r\n');
    assert.deepEqual(await first,{answer:'한글'});
    const second=pipe.request({});
    pipe.close();pipe.close();
    await assert.rejects(second);
    assert.equal(closed,1);assert.equal(p.killed,true);
});
test('malformed replies, revocation, timeout and partial checks fail closed',async()=>{
    for(const mode of ['bad','revoked','timeout']){
        let grant=true;
        const p=mockChild();
        const pipe=new ModelPipe(p,()=>{if(!grant)throw Error();},()=>{});
        const sent=pipe.request({},10);
        if(mode==='revoked'){grant=false;p.stdout.write('{}\n');}
        if(mode==='bad')p.stdout.write('{oops}\n');
        await assert.rejects(sent);
        assert.equal(p.killed,true);
    }
    for(const r of [{before:[],after:[],passed:true},{before:[{ok:true}],after:[{ok:false}],passed:true}])
        assert.throws(()=>checkResult(r));
});
test('CPU lock blocks model before interpreter lookup',async()=>{
    const host=new Native('D:\\engine',()=>[]);
    let touched=false;
    host.interpreter=async()=>{touched=true;throw Error();};
    const old=process.env.QAGENT_CPU_ONLY;
    try{
        process.env.QAGENT_CPU_ONLY='1';
        await assert.rejects(host.model(()=>true,()=>{}),/차단/);
        assert.equal(touched,false);
    }finally{
        if(old===undefined)delete process.env.QAGENT_CPU_ONLY;
        else process.env.QAGENT_CPU_ONLY=old;
    }
});

// No subprocess, network, disk writes or model. The host and all dialogs live in memory.
function fixture(t){
    const before='def f(x): return x+1',after='def f(x): return x-1';
    const folder='D:\\demo',file='source.py',events=[],dialog=[],diffs=[],packets=[];
    const state={before,after,events,dialog,diffs,packets,grant:true,refuse:'',pass:true,auto:'off',edits:0};
    const doc=state.doc={uri:{scheme:'file',fsPath:folder+'\\'+file},isClosed:false,isDirty:false,version:2,
        text:before,getText(){return this.text;},positionAt:i=>i};
    const editor={document:doc,selection:{active:{line:0}},edit:async(cb,opts)=>{
        assert.deepEqual(opts,{undoStopBefore:true,undoStopAfter:true});
        cb({replace:(_,s)=>{doc.text=s;doc.isDirty=true;doc.version++;state.edits++;}});return true;
    }};
    const picks=['D:\\bin\\llama-server.exe','D:\\models\\first.gguf'];
    state.store=[];state.stamp='a'.repeat(64);
    const vscode={ProgressLocation:{Notification:1},workspace:{isTrusted:true,textDocuments:[doc],getConfiguration:()=>({
        inspect:()=>({globalValue:state.grant}),get:()=>state.auto
    })},env:{},window:{activeTextEditor:editor,state:{focused:true},
        showInputBox:async options=>{
            if(options.password){state.keyPrompts++;return state.noKey?undefined:state.secret;}
            const v=options.value||'test-local';
            assert.equal(options.validateInput(v),undefined);
            assert(options.validateInput('https://remote.test'));
            return v;
        },
        showQuickPick:async (choices,opt)=>state.cancelProfile?undefined:opt?.canPickMany?choices:choices[0].op?
            (state.storeChoice?choices.find(x=>x.op===state.storeChoice):choices[0]):choices[state.cuda?1:0],
        withProgress:async(_,fn)=>fn({report:()=>{}},{onCancellationRequested:()=>({dispose(){}})}),
        showInformationMessage:async()=>undefined,
        showOpenDialog:async()=>[{scheme:'file',fsPath:picks.shift()}],
        showTextDocument:async()=>editor,showWarningMessage:async(_,detail,yes,save)=>{
            assert(detail.modal);dialog.push(yes);state.lastDetail=detail.detail;
            if(state.onDialog)state.onDialog(yes);
            return yes===state.refuse?undefined:state.keep&&save?save:yes;
        }},Range:class {}};
    state.work=vscode.workspace;
    state.diagOpened=state.diagClosed=0;
    state.attached=state.detached=state.keyPrompts=0;
    state.secret='test.'+'X'.repeat(27);
    const native={
        manage:async(guard,signal,root,profile,op,stamp,progress)=>{
            guard();assert(!signal.aborted);state.store.push({root,profile,op,stamp});
            if(op!=='status')assert.equal(stamp,state.stamp);
            if(op==='install')state.ready=true;
            progress('검사',1,2);
            return {stamp:state.stamp,profile,model:'Qwen4',modelBytes:33*2**30,transfer:34*2**30,
                required:37*2**30,free:state.space??50*2**30,runtime:['cpu.zip'],location:'D:\\store',
                modelStored:0,runtimeStored:0,ready:!!state.ready,hasModel:!!state.ready,hasRuntime:!!state.ready};
        },
        attach:async(guard,stop)=>{
            guard();state.attached++;
            let closed=false;
            return {close:()=>{if(!closed){closed=true;state.detached++;stop();}},request:async p=>{
                guard();packets.push(p);
                if(p.exe)return {profile:'attach',pin:'a'.repeat(64),binary:'b'.repeat(64)};
                if(p.attach)return {profile:'attach',endpoint:'127.0.0.1:8080',alias:state.mismatch?'other':'test-local'};
                return {answer:'offline response'};
            }};
        },
        diagnostic:async guard=>{
            guard();state.diagOpened++;
            let closed=false;
            return {
                close:()=>{if(!closed)state.diagClosed++;closed=true;},
                request:async payload=>{
                    guard();packets.push(payload);
                    if(state.cancelDuring)state.ai.stop();
                    return {diagnostic:sampleGpu};
                }
            };
        },
        model:async(guard,onStop,gpu)=>{
            guard();
            state.gpu=gpu;
            return {close:onStop,request:async r=>{
                guard();packets.push(r);
                if(r.managed)return {pin:'pin',profile:r.profile,exe:'D:\\store\\llama-server.exe',model:'D:\\store\\m.gguf',parts:2};
                if(r.exe)return {pin:'pin',profile:state.mismatch?'invalid':r.profile,parts:1};
                if(r.start)return {profile:r.profile,endpoint:'127.0.0.1:1'};
                return {answer:'offline response'};
            }};
        },
        call:async p=>{
            if(p.op==='scope')return {token:'scope',reviewable:state.extraPaths?Array(7).fill(file):[file,'other.py']};
            if(p.op==='reviewContext'){
                state.reviewInput=p;
                return {paths:p.paths,area:p.area,messages:[{role:'user',content:p.paths.join(' ')}],proof:state.changedReview?'stale':'ok'};
            }
            if(p.op==='reviewResult'){
                assert.equal(p.proof,'ok');
                return {explanation:'검토 완료',locations:state.reviewLocations};
            }
            if(p.op==='context')return {messages:[{content:before}],body:before,name:'f',stamp:'id',original:before};
            if(p.op==='proposal')return {after,candidate:after,explanation:'changed',locations:state.reviewLocations,fingerprint:createHash('sha256').update(after).digest('hex')};
            if(p.op==='locate')return {body:state.diskChanged?'other':before};
            if(p.op==='recovery'){
                const body=state.disk??before,bom=!!state.bom;
                return {stamp:'id',body,bom,raw:createHash('sha256').update((bom?'\ufeff':'')+body).digest('hex')};
            }
            if(p.op==='projectTests')return {stamp:'id',target:file,files:{[file]:before,'test_source.py':'private local test'},tests:['test_source.py']};
            if(p.op==='examples')return {before:[{ok:false}],after:[{ok:state.pass}],passed:state.pass};
            throw Error('unknown operation');
        },
        isolated:async input=>{
            state.isolatedInput=input;
            if(input.kind!=='project'||state.projectPass===undefined)throw Error('격리 불가');
            const before={pass:1,fail:1,skip:0,error:0};
            return {before,after:state.projectPass?{...before,pass:2,fail:0}:before,passed:state.projectPass,
                total:2,failed:state.projectPass?[]:['failed_one'],testDigest:'a'.repeat(64)};
        }
    };
    state.secrets=new Map();
    const secrets={get:async k=>state.secrets.get(k),delete:async k=>state.secrets.delete(k),
        store:async(k,v)=>{if(state.secretFail)throw Error();state.secrets.set(k,v);}};
    const ui={secrets,post:r=>events.push(r.ai),folder:()=>folder,preview:(key,text)=>{state.preview=text;return {};},
        diff:async(...values)=>diffs.push(values)};
    const Module=require('node:module'),load=Module._load;
    const platform=Object.getOwnPropertyDescriptor(process,'platform');
    t.after(()=>Object.defineProperty(process,'platform',platform));
    Object.defineProperty(process,'platform',{value:'win32',configurable:true});
    const key=require.resolve('../dist/winAI');
    try{
        Module._load=function(name,...rest){
            if(name==='vscode')return vscode;
            if(name==='node:fs/promises')return {lstat:async()=>({isFile:()=>true,nlink:1,mode:0o644})};
            if(name==='./winHost')return {...require('../dist/winHost'),gpuPermitted:()=>!state.denyGPU};
            if(name==='./execution')return {executionEnv:(_,p)=>executionEnv({},p),userPermission:v=>v.globalValue};
            return load.call(this,name,...rest);
        };
        delete require.cache[key];
        state.ai=new (require(key).WinAI)(native,ui);
    }finally{Module._load=load;delete require.cache[key];}
    state.do=(op,cases='never transmit this')=>state.ai.action(op,'subtract',cases);
    return state;
}


test('existing server checks only the selected program and port before approval',async t=>{
    const s=fixture(t);
    s.refuse='기존 서버 연결';
    await s.do('modelAttach');
    assert.equal(s.detached,1);
    assert.deepEqual(s.packets,[{folder:'D:\\demo',exe:'D:\\bin\\llama-server.exe',port:8080,alias:'test-local'}]);
    assert.equal(s.keyPrompts,0);
    assert.equal(s.events.at(-1).endpoint,'');
});
test('attaching keeps the secret out of the webview, retains approval, diff and undo',async t=>{
    const s=fixture(t);
    await s.do('modelAttach');
    assert.equal(s.attached,1);
    assert.equal(s.packets.length,2);
    assert.deepEqual(s.packets[1],{attach:'a'.repeat(64),key:s.secret});
    assert.equal(s.events.at(-1).attached,true);
    s.refuse='이번 한 번 전송';
    await s.do('fix');
    assert.equal(s.packets.length,2);
    s.refuse='';
    await s.do('fix');
    assert.equal(s.diffs.length,1);
    assert(!JSON.stringify(s.packets[2]).includes('never transmit'));
    await s.do('compareExamples');
    await s.do('applyBuffer');
    assert.equal(s.doc.text,s.after);
    await s.do('undoBuffer');
    assert.equal(s.doc.text,s.before);
    s.ai.stop();
    assert.equal(s.detached,1);
    assert.equal(s.events.at(-1).endpoint,'');
    assert(!JSON.stringify([s.events,s.dialog,s.preview,s.diffs]).includes(s.secret));
});
test('stale or cancelled requests never authorize the external server',async t=>{
    const s=fixture(t);
    s.onDialog=()=>s.ai.stop();
    await assert.rejects(s.do('modelAttach'));
    assert.equal(s.packets.length,1);
    assert.equal(s.keyPrompts,0);
});
test('masked GPU, untrusted folder and revoked permission block attach',async t=>{
    const s=fixture(t);
    s.denyGPU=true;
    await assert.rejects(s.do('modelAttach'));
    s.denyGPU=false;s.work.isTrusted=false;
    await assert.rejects(s.do('modelAttach'));
    s.work.isTrusted=true;s.grant=false;
    await assert.rejects(s.do('modelAttach'));
    assert.equal(s.attached,0);
});
test('wrong server identity is not shown as connected',async t=>{
    const s=fixture(t);
    s.mismatch=true;
    await assert.rejects(s.do('modelAttach'));
    assert.equal(s.events.at(-1).endpoint,'');
    assert.equal(s.detached,1);
});
test('cancelling the password prompt ends the coordinator without sending a key',async t=>{
    const s=fixture(t);
    s.noKey=true;
    await s.do('modelAttach');
    assert.equal(s.packets.length,1);
    assert.equal(s.detached,1);
});
test('external client obeys CPU lock before interpreter lookup',async()=>{
    const host=new Native('D:\\engine',()=>[]);
    let touched=false;
    host.interpreter=async()=>{touched=true;throw Error();};
    const old=process.env.QAGENT_CPU_ONLY;
    process.env.QAGENT_CPU_ONLY='1';
    try{
        await assert.rejects(host.attach(()=>true,()=>{}));
        assert.equal(touched,false);
    }finally{
        if(old===undefined)delete process.env.QAGENT_CPU_ONLY;
        else process.env.QAGENT_CPU_ONLY=old;
    }
});

test('GPU selection is per session and still needs separate startup consent',async t=>{
    const s=fixture(t);
    s.cancelProfile=true;
    await s.do('modelStart');
    assert.equal(s.packets.length,0);
    s.cancelProfile=false;
    s.cuda=true;
    s.refuse='GPU 검사 및 시작';
    await s.do('modelStart');
    assert.equal(s.packets.length,1);
    assert.equal(s.gpu,true);
    assert.match(s.lastDetail,/계산 목록.*GPU 메모리가 부족/);
    assert.match(s.lastDetail,/취소하세요/);
    assert.match(s.lastDetail,/시작한 서버만 종료/);
    assert.equal(s.packets[0].profile,'cuda');
    assert.equal(s.events.at(-1).endpoint,'');
});
test('GPU approval binds profile and fingerprint',async t=>{
    const s=fixture(t);
    s.cuda=true;
    await s.do('modelStart');
    assert.deepEqual(s.packets[1],{start:'pin',profile:'cuda',gpuPolicy:'desktop-v1'});
    assert.match(s.events.at(-1).endpoint,/CUDA/);
});
test('CPU approval cannot authorize sharing or trigger a GPU diagnostic',async t=>{
    const s=fixture(t);
    await s.do('modelStart');
    assert.deepEqual(s.packets[1],{start:'pin',profile:'cpu'});
    assert.doesNotMatch(s.lastDetail,/GPU 메모리/);
    assert.equal(s.diagOpened,0);
});
test('revocation during GPU warning prevents the launch packet',async t=>{
    const s=fixture(t);
    s.cuda=true;
    s.onDialog=()=>{s.grant=false;};
    await assert.rejects(s.do('modelStart'));
    assert.equal(s.packets.length,1);
    assert.equal(s.diagOpened,0);
});
test('profile mismatch halts before start',async t=>{
    const s=fixture(t);
    s.mismatch=true;
    await assert.rejects(s.do('modelStart'),/실행 방식/);
    assert.equal(s.packets.length,1);
});
test('GPU visibility masks and environment denials survive a UI grant',()=>{
    for(const env of [{CUDA_VISIBLE_DEVICES:''},{CUDA_VISIBLE_DEVICES:'1'},{NVIDIA_VISIBLE_DEVICES:'void'},
            {NVIDIA_VISIBLE_DEVICES:'none'},{QAGENT_ALLOW_GPU:'0'}])assert.equal(gpuPermitted(env),false);
    assert.equal(gpuPermitted({CUDA_VISIBLE_DEVICES:'0',NVIDIA_VISIBLE_DEVICES:'all'}),true);
});

test('request consent, preview, independent checks, edit and guarded Undo',async t=>{
    const s=fixture(t);
    await s.do('modelStart');
    s.refuse='이번 한 번 전송';await s.do('fix');
    assert.equal(s.packets.length,2);
    s.refuse='';await s.do('fix');
    assert.deepEqual(JSON.parse(s.preview),s.packets[2]);
    assert(!JSON.stringify(s.packets).includes('never transmit'));
    assert.deepEqual(s.diffs[0].slice(1),[s.before,s.after]);
    await assert.rejects(s.do('applyBuffer'));
    await s.do('compareExamples');
    await assert.rejects(s.do('applyBuffer','changed inputs'));
    s.refuse='버퍼에 적용';await s.do('applyBuffer');assert.equal(s.edits,0);
    s.refuse='';await s.do('applyBuffer');assert.equal(s.doc.text,s.after);
    s.ai.stop();await s.do('undoBuffer');assert.equal(s.doc.text,s.before);
    assert.equal(s.edits,2);await assert.rejects(s.do('undoBuffer'));
});
test('failed checks, unavailable sandbox, stale version, Auto Save or disk edits block changes',async t=>{
    const s=fixture(t);
    await s.do('modelStart');await s.do('generate');
    s.pass=false;await s.do('compareExamples');await assert.rejects(s.do('applyBuffer'));
    s.pass=true;await s.do('compareExamples');
    await assert.rejects(s.do('isolated'),/격리/);await assert.rejects(s.do('applyBuffer'));
    await s.do('compareExamples');
    s.auto='afterDelay';await assert.rejects(s.do('applyBuffer'));
    s.auto='off';s.diskChanged=true;await assert.rejects(s.do('applyBuffer'));
    s.diskChanged=false;s.doc.version++;await assert.rejects(s.do('applyBuffer'));
    assert.equal(s.edits,0);
});
test('revoking while confirming a request prevents sending or applying',async t=>{
    const s=fixture(t);
    await s.do('modelStart');
    s.onDialog=yes=>{if(yes==='이번 한 번 전송')s.ai.stop();};
    await assert.rejects(s.do('review'));
    assert.equal(s.packets.length,2);assert.equal(s.edits,0);
});
test('other edits disable Undo and session cancellation discards pending proposals',async t=>{
    const s=fixture(t);
    await s.do('modelStart');await s.do('fix');await s.do('compareExamples');await s.do('applyBuffer');
    s.doc.version++;await assert.rejects(s.do('undoBuffer'));assert.equal(s.edits,1);
});

const {gpuNotice}=require('../dist/winGpu');
const sampleGpu={at:1798000000,reasons:[],free:29217,used:2971,ram:20200,diskMiB:2061312,util:5,apps:34,
    types:{compute:0,mps:0,mixed:34,graphics:0,unknown:0},activity:'quiet',covered:34,active:0,samples:3};

test('CPU gate denies diagnostics before the interpreter',async()=>{
    const native=new Native('D:\\engine',()=>[]);
    let touched=false;
    native.interpreter=async()=>{touched=true;throw Error();};
    const old=process.env.QAGENT_CPU_ONLY;
    try{
        process.env.QAGENT_CPU_ONLY='1';
        await assert.rejects(native.diagnostic(()=>true),/차단/);
        assert(!touched);
    }finally{
        if(old===undefined)delete process.env.QAGENT_CPU_ONLY;
        else process.env.QAGENT_CPU_ONLY=old;
    }
});
test('resource denials propagate from the supervised model pipe without raw process data',async()=>{
    const child=mockChild(),pipe=new ModelPipe(child,()=>{},()=>{});
    const response=pipe.request({start:'mock'});
    child.stdout.write(JSON.stringify({gpuBlock:{...sampleGpu,util:20,reasons:['util'],raw:'PRIVATE-PROCESS'}})+'\n');
    await assert.rejects(response,e=>/GPU 실행 차단/.test(e.message)&&/사용률이 20%/.test(e.message)&&/34개/.test(e.message)&&
        /29,217/.test(e.message)&&!e.message.includes('PRIVATE-PROCESS'));
    assert(child.killed);
    for(const code of ['other','lock','wsl','scan','lost','appQuery','system','smi','unreadable'])
        assert.match(gpuNotice({at:1798000000,reasons:[code]},false),/차단/);
});
test('CUDA OOM closes the supervised session and displays no raw model error',async()=>{
    const child=mockChild(),pipe=new ModelPipe(child,()=>{},()=>{});
    const response=pipe.request({messages:[]});
    child.stdout.write(JSON.stringify({gpuBlock:{at:1798000000,reasons:['oom'],raw:'PRIVATE'}})+'\n');
    await assert.rejects(response,e=>/GPU 실행 중단/.test(e.message)&&/메모리 할당/.test(e.message)&&
        /서버를 종료/.test(e.message)&&!e.message.includes('PRIVATE'));
    assert(child.killed);
    await assert.rejects(pipe.request({}));
});
test('diagnostic result has no authority even when idle, incomplete or forged',()=>{
    const s=gpuNotice(sampleGpu,true);
    assert.match(s,/개수는 참고용/);assert.match(s,/감지하지 못했습니다/);
    assert.doesNotMatch(s,/목록이 비어 있어야|실행 가능|시작해도 안전/);
    assert.match(gpuNotice({...sampleGpu,activity:'observed',active:2},true),/활동을 감지했습니다/);
    assert.match(gpuNotice({...sampleGpu,activity:'unknown',note:'identity',covered:1},true),/판정 불가/);
    for(const bad of [{at:'secret'},{reasons:['__proto__']},{apps:'abc'},{activity:'approved'},
            {active:-1},{samples:2},{covered:33},{activity:'unknown',note:'user text'}])
        assert.throws(()=>gpuNotice({...sampleGpu,...bad},true),/불완전/);
});
test('missing compute samples are never presented as zero activity',()=>{
    for(const covered of [0,10]){
        const message=gpuNotice({...sampleGpu,covered,activity:'unknown',note:'coverage'},true);
        assert.match(message,/판정 불가/);
        assert(message.includes(covered+'/34개'));
        assert.doesNotMatch(message,/활동 관측 0개|활동을 감지하지 못했습니다/);
    }
});
test('diagnosis needs fresh consent each time, sends only the fixed op and never connects',async t=>{
    const s=fixture(t);
    s.refuse='한 번 진단';await s.do('gpuDiagnose');assert.equal(s.diagOpened,0);
    s.refuse='';
    for(let i=0;i<2;i++){
        await s.do('gpuDiagnose');
        assert.equal(s.events.at(-1).endpoint,'');
        assert.match(s.events.at(-1).message,/계산 및 그래픽 34/);
        assert(s.events.at(-1).canDiagnose);
    }
    assert.deepEqual(s.dialog,['한 번 진단','한 번 진단','한 번 진단']);
    assert.deepEqual(s.packets,[{op:'diagnose'},{op:'diagnose'}]);
    assert.equal(s.diagClosed,2);assert.equal(s.gpu,undefined);
    await assert.rejects(s.do('review'),/먼저 시작/);
});
test('trust, masks and permission revocation prevent diagnostic launch',async t=>{
    const s=fixture(t);
    s.grant=false;await assert.rejects(s.do('gpuDiagnose'));
    s.grant=true;s.work.isTrusted=false;await assert.rejects(s.do('gpuDiagnose'));
    s.work.isTrusted=true;s.denyGPU=true;await assert.rejects(s.do('gpuDiagnose'));
    s.denyGPU=false;s.onDialog=()=>s.ai.stop();await assert.rejects(s.do('gpuDiagnose'));
    assert.equal(s.diagOpened,0);
});
test('diagnostics cannot interrupt a model or publish a stale asynchronous result',async t=>{
    const s=fixture(t);
    await s.do('modelStart');
    await assert.rejects(s.do('gpuDiagnose'),/현재 세션/);
    assert.equal(s.diagOpened,0);
    s.ai.stop();
    s.cancelDuring=true;
    await s.do('gpuDiagnose');
    assert.equal(s.diagClosed,1);
    assert(!s.events.some(e=>e.message?.includes('계산 및 그래픽 34')));
});

test('GPU counter provenance separates unexposed engines, unrelated work and missing coverage',()=>{
    const row={rows:68,targets:68,nodes:1,badStatus:0,badValue:0,duplicates:0,paired:34,busy:5};
    const result=(groups,overrides={})=>gpuNotice({...sampleGpu,activity:'unknown',note:'coverage',covered:0,
        engines:{identified:34,mapped:34,families:groups},...overrides},true);
    const gfx={'3d':row,copy:row};
    const msg=result(gfx);
    assert.match(msg,/3D 1개/);
    assert.match(msg,/오류·중복 0건/);
    assert.match(msg,/식별되는 엔진이 없었습니다/);
    assert.match(msg,/판정 불가/);
    assert.doesNotMatch(msg,/활동 관측 0개/);
    assert.match(result({...gfx,compute:{...row,targets:0,paired:0,busy:0}}),/대상 프로세스에 해당하는/);
    assert.match(result({...gfx,cuda:{...row,targets:66,paired:33}},{covered:33}),/두 구간의 계산 표본/);
    assert.match(result({compute:row},{activity:'observed',note:undefined,covered:34,active:5}),/활동을 감지/);
    assert.throws(()=>result(gfx,{activity:'quiet',covered:34,active:0}),/불완전/);
});
test('GPU counter display rejects raw labels and impossible data',()=>{
    const row={rows:68,targets:68,nodes:1,badStatus:0,badValue:0,duplicates:0,paired:34,busy:5};
    for(const families of [{'pid_123456':row},{'3d':{...row,busy:35}},{'3d':{...row,duplicates:1}},
            {'3d':{...row,nodes:0}}, {unconfirmed:{...row,badStatus:'private'}},{}]){
        assert.throws(()=>gpuNotice({...sampleGpu,activity:'unknown',note:'coverage',covered:0,
            engines:{identified:34,mapped:34,families}},true),/불완전/);
    }
});

test('management stream handles fragmented progress, malformed data and cancellation',async()=>{
    const final={profile:'cpu',stamp:'a'.repeat(64)};
    for(const cause of ['ok','cancel','revoked','bad','exit','duplicate']){
        const child=mockChild(),controller=new AbortController(),seen=[];
        const job=storeTask(child,{profile:'cpu'},()=>{if(cause==='revoked')throw Error();},
            controller.signal,(...row)=>seen.push(row));
        child.stdout.write('{"progress":"받기",');
        child.stdout.write('"done":1,"total":3}\r\n'+JSON.stringify(final)+'\n');
        if(cause==='cancel')controller.abort();
        if(cause==='bad')child.stdout.write('bad');
        if(cause==='duplicate')child.stdout.write('{}\n');
        child.emit('close',cause==='exit'?1:0);
        if(cause==='ok'){
            assert.deepEqual(await job,final);
            assert.deepEqual(seen,[['받기',1,3]]);
        }else await assert.rejects(job);
    }
});
test('CPU lock prevents even a store status child before interpreter lookup',async()=>{
    const host=new Native('D:\\engine',()=>[]);
    host.interpreter=async()=>assert.fail('interpreter probed');
    const prior=process.env.QAGENT_CPU_ONLY;
    try{
        process.env.QAGENT_CPU_ONLY='1';
        for(const op of ['status','install','removeModel']){
            await assert.rejects(host.manage(()=>true,new AbortController().signal,'D:\\demo','cpu',op,'',()=>{}),/차단/);
        }
    }finally{
        if(prior===undefined)delete process.env.QAGENT_CPU_ONLY;
        else process.env.QAGENT_CPU_ONLY=prior;
    }
});
test('store actions require trust and a native confirmation with sources and disk estimate',async t=>{
    const s=fixture(t);
    s.work.isTrusted=false;
    await assert.rejects(s.do('modelManage'));
    s.work.isTrusted=true;s.grant=false;
    await assert.rejects(s.do('modelManage'));
    assert.equal(s.store.length,0);
    s.grant=true;s.refuse='다운로드 및 설치';
    await s.do('modelManage');
    assert.deepEqual(s.store.map(r=>r.op),['status']);
    assert.match(s.lastDetail,/GitHub/);
    assert.match(s.lastDetail,/Hugging Face/);
    assert.match(s.lastDetail,/GiB/);
    assert.equal(s.packets.length,0);
    s.refuse='';s.space=0;
    await assert.rejects(s.do('modelManage'),/공간/);
    assert.equal(s.store.length,2);
});
test('no model launch on install, no hidden workspace input, separate opt-in for deletion',async t=>{
    const s=fixture(t);
    await s.do('modelManage');
    assert.deepEqual(s.store.map(r=>r.op),['status','install']);
    assert(!JSON.stringify(s.store).includes('never transmit'));
    assert.equal(s.packets.length,0);
    s.storeChoice='removeModel';s.refuse='영구 삭제';
    await s.do('modelManage');
    assert.equal(s.store.at(-1).op,'status');
    s.refuse='';
    await s.do('modelManage');
    assert.equal(s.store.at(-1).op,'removeModel');
    assert.equal(s.store.at(-1).stamp,s.stamp);
    assert.equal(s.packets.length,0);
});
test('stopping or revoking after the store dialog prevents installation',async t=>{
    const s=fixture(t);
    s.onDialog=()=>s.ai.stop();
    await assert.rejects(s.do('modelManage'));
    assert.deepEqual(s.store.map(r=>r.op),['status']);
    s.onDialog=()=>{s.grant=false;};
    await assert.rejects(s.do('modelManage'));
    assert.deepEqual(s.store.map(r=>r.op),['status','status']);
});
test('managed start preserves standard GPU approval and sends only a store stamp',async t=>{
    const s=fixture(t);
    s.ready=true;s.cuda=true;s.refuse='GPU 검사 및 시작';
    await s.do('modelManage');
    assert.deepEqual(s.packets,[{folder:'D:\\demo',profile:'cuda',managed:true,stamp:s.stamp}]);
    assert.match(s.lastDetail,/24개 레이어/);
    s.refuse='';
    await s.do('modelManage');
    assert.equal(s.gpu,true);
    assert.deepEqual(s.packets.at(-1),{start:'pin',profile:'cuda',gpuPolicy:'desktop-v1'});
    await assert.rejects(s.do('modelManage'),/종료/);
});
test('managed verify and CPU launch are distinct from transfer',async t=>{
    const s=fixture(t);
    s.ready=true;s.storeChoice='verify';
    await s.do('modelManage');
    assert.equal(s.packets.length,0);
    s.storeChoice='start';
    await s.do('modelManage');
    assert.deepEqual(s.store.map(r=>r.op),['status','verify','status']);
    assert.equal(s.gpu,false);
    assert.deepEqual(s.packets.at(-1),{start:'pin',profile:'cpu'});
});

test('Windows webview cannot send paths, workspace data or download commands through model manager',()=>{
    const {JSDOM}=require('jsdom');
    const Module=require('node:module'),load=Module._load;
    const key=require.resolve('../dist/windows'),dispose=()=>({dispose(){}});
    let panel;
    const api={workspace:{onDidSaveTextDocument:dispose,onDidChangeWorkspaceFolders:dispose,onDidChangeConfiguration:dispose,
        registerTextDocumentContentProvider:dispose,onDidCloseTextDocument:dispose},
        window:{registerWebviewViewProvider:(_,p)=>{panel=p;return dispose();}},commands:{registerCommand:dispose}};
    try{
        Module._load=function(name,...args){return name==='vscode'?api:load.call(this,name,...args);};
        require(key).activate({extensionPath:'D:\\qa',subscriptions:[]});
    }finally{Module._load=load;delete require.cache[key];}
    const view={webview:{onDidReceiveMessage:dispose},onDidDispose:dispose};
    panel.resolveWebviewView(view);
    const w=new JSDOM(view.webview.html,{runScripts:'outside-only'}).window;
    const sent=[],node=id=>w.document.getElementById(id);
    const update=data=>w.dispatchEvent(new w.MessageEvent('message',{data}));
    try{
        w.acquireVsCodeApi=()=>({postMessage:v=>sent.push(JSON.parse(JSON.stringify(v)))});
        w.eval(w.document.querySelector('script').textContent);
        assert.equal(node('modelManage').hidden,true);
        update({ai:{allowed:true,endpoint:''}});
        assert.equal(node('modelManage').hidden,false);
        for(const id of ['task','cases','question'])node(id).value='exclude this';
        node('modelManage').click();
        assert.deepEqual(sent.at(-1),{op:'modelManage'});
        update({ai:{hasFolder:false,allowed:true,endpoint:''}});
        assert(node('modelManage').hidden&&node('recovery').hidden);
        update({ai:{hasFolder:true,allowed:false,endpoint:''}});
        assert(!node('recovery').hidden&&node('modelManage').hidden);
        for(const op of ['restoreSaved','deleteSaved','projectTests']){
            node(op).click();assert.deepEqual(sent.at(-1),{op});
        }
        for(const op of ['gitReview','reviewFiles']){
            node(op).click();assert.deepEqual(sent.at(-1),{op,task:'exclude this'});
        }
        for(const op of ['whyGit','whyDiff','whyFile','whyProposal']){
            node(op).click();assert.deepEqual(sent.at(-1),{op,text:'exclude this'});
        }
        const original='<img src=x> 결제.py 3행';
        update({ai:{message:original,locations:[
            {path:'결제.py',line:3,actual:4,status:'mismatch',version:'WORKTREE',source:'return "<script>0</script>"'},
            {path:'환불.py',line:2,status:'lineOnly'},
            {line:99,status:'unknown'}
        ]}});
        assert.match(node('locations').textContent,/위치 확인 필요 · 결제\.py 3행.*저장 파일 4행/);
        assert.match(node('locations').textContent,/줄 범위만 확인.*파일 확인 필요/);
        assert.equal(node('feedback').textContent,original);
        assert(!node('locations').querySelector('a,script,button')&&!node('feedback').querySelector('img'));
        update({ai:{message:'새 답변',locations:[]}});
        assert.match(node('locations').textContent,/줄 번호를 찾지 못했습니다/);
        update({ai:{message:'취소'}});
        assert(node('locations').hidden&&!node('locations').textContent);
        update({busy:true});
        assert(node('modelManage').disabled);
        assert(!node('modelStop').disabled);
        update({busy:false,ai:{allowed:true,endpoint:'local'}});
        assert(node('modelManage').hidden);
        update({ai:{allowed:false,endpoint:''}});
        assert(node('modelManage').hidden);
    }finally{w.close();}
});

async function proposal(s){
    await s.do('modelStart');await s.do('fix');await s.do('compareExamples');
}
async function saved(s){
    await proposal(s);s.keep=true;
    await s.do('applyBuffer');
    assert.equal(s.secrets.size,1);
    s.doc.isDirty=false;s.disk=s.after;s.ai.saved(s.doc);
    s.ai.stop();s.grant=false;
}
test('saved recovery is opt-in and can be used offline after session closure',async t=>{
    const s=fixture(t);
    await saved(s);
    const prior=s.packets.length;
    assert.equal(s.events.at(-1).undo,false);
    s.refuse='원문을 버퍼에 복원';
    await s.do('restoreSaved');
    assert.equal(s.doc.text,s.after);
    s.refuse='';
    await s.do('restoreSaved');
    assert.deepEqual(s.diffs.at(-1).slice(1),[s.after,s.before]);
    assert(s.doc.isDirty);assert.equal(s.doc.text,s.before);assert.equal(s.disk,s.after);
    s.refuse='복원본 영구 삭제';await s.do('deleteSaved');assert.equal(s.secrets.size,1);
    s.refuse='';await s.do('deleteSaved');assert.equal(s.secrets.size,0);
    await assert.rejects(s.do('restoreSaved'));
    assert.equal(s.packets.length,prior);
});
test('default buffer edit and cancellation do not persist source',async t=>{
    const s=fixture(t);await proposal(s);
    s.refuse='버퍼에 적용';await s.do('applyBuffer');
    assert.equal(s.secrets.size,0);assert.equal(s.edits,0);
    s.refuse='';await s.do('applyBuffer');assert.equal(s.secrets.size,0);
});
test('saved recovery refuses changed bytes, BOM, stale version, dirty documents and Auto Save',async t=>{
    const s=fixture(t);
    await saved(s);
    s.disk='other';await assert.rejects(s.do('restoreSaved'));
    s.disk=s.after;s.bom=true;await assert.rejects(s.do('restoreSaved'));
    s.bom=false;s.doc.isDirty=true;await assert.rejects(s.do('restoreSaved'));
    s.doc.isDirty=false;s.auto='afterDelay';await assert.rejects(s.do('restoreSaved'));
    s.auto='off';s.work.isTrusted=false;await assert.rejects(s.do('restoreSaved'));
    s.work.isTrusted=true;s.onDialog=()=>s.doc.version++;
    await assert.rejects(s.do('restoreSaved'));
    assert.equal(s.edits,1);
});
test('corrupted, revoked and cross-project recovery records cannot change the buffer',async t=>{
    const s=fixture(t);await saved(s);
    const [key,raw]=[...s.secrets.entries()][0];
    for(const update of [{original:'edited'},{key:'elsewhere'},{bom:true}]){
        s.secrets.set(key,JSON.stringify({...JSON.parse(raw),...update}));
        await assert.rejects(s.do('restoreSaved'));
    }
    s.secrets.set(key,raw);
    s.onDialog=()=>s.secrets.clear();
    await assert.rejects(s.do('restoreSaved'));
    assert.equal(s.edits,1);
});
test('secret storage failure blocks opt-in edit without exposing original code',async t=>{
    const s=fixture(t);await proposal(s);s.keep=true;s.secretFail=true;
    await assert.rejects(s.do('applyBuffer'),/보관할 수 없어/);
    assert.equal(s.edits,0);
});
test('project tests use reviewed snapshot only, require approval and never go to model',async t=>{
    const s=fixture(t);
    await proposal(s);
    s.refuse='프로젝트 격리 검사';await s.do('projectTests');assert(!s.isolatedInput);
    s.refuse='';s.projectPass=true;await s.do('projectTests');
    assert.equal(s.isolatedInput.files['test_source.py'],'private local test');
    assert.equal(s.isolatedInput.after,s.after);
    assert(!JSON.stringify(s.packets).includes('private local test'));
    assert(s.events.at(-1).checked);
    await s.do('applyBuffer');assert.equal(s.doc.text,s.after);
    assert.match(s.lastDetail,/프로젝트 2건 통과/);
});
test('failed or unavailable project isolation cannot be overridden by a static recheck',async t=>{
    const s=fixture(t);
    await proposal(s);
    await assert.rejects(s.do('projectTests'),/격리 불가/);
    await s.do('compareExamples');await assert.rejects(s.do('applyBuffer'));
    s.projectPass=false;await s.do('projectTests');assert(!s.events.at(-1).checked);
    await s.do('compareExamples');await assert.rejects(s.do('applyBuffer'));
    s.projectPass=true;await s.do('projectTests');
    s.work.textDocuments.push({uri:{scheme:'file',fsPath:'D:\\demo\\more.py'},isDirty:true});
    await assert.rejects(s.do('applyBuffer'));assert.equal(s.edits,0);
});
test('project reports reject incomplete, skipped or inconsistent success',()=>{
    const {projectSummary}=require('../dist/winModel');
    const a={pass:1,fail:0,error:0,skip:0},valid={before:a,after:a,total:1,passed:true,testDigest:'a'.repeat(64),failed:[]};
    assert.match(projectSummary(valid),/통과/);
    for(const changed of [{after:{...a,pass:0,skip:1}},{total:2},{testDigest:'invalid'},{after:null},{passed:false}])
        assert.throws(()=>projectSummary({...valid,...changed}));
});

test('multi-file and Git reviews require the approved snapshot and only send its messages',async t=>{
    const s=fixture(t);
    await s.do('modelStart');
    for(const mode of ['reviewFiles','gitReview']){
        const n=s.packets.length;
        await s.do(mode);
        assert.equal(s.packets.length,n+1);
        assert.deepEqual(s.packets.at(-1),JSON.parse(s.preview));
        assert.equal(s.reviewInput.area,mode==='gitReview'?'unstaged':'files');
        assert.deepEqual(s.reviewInput.paths,['source.py','other.py']);
        assert(!/never transmit|test_source|private local/.test(s.preview));
        assert.match(s.lastDetail,/other\.py/);
        assert.match(s.events.at(-1).message,/검토 완료/);
        assert.equal(s.edits,0);
    }
});
test('local citations stay separate from the model text and never enter later requests',async t=>{
    const s=fixture(t);
    await s.do('modelStart');
    s.reviewLocations=[{path:'source.py',line:3,status:'mismatch',actual:4,version:'WORKTREE',source:'local_only_proof()'}];
    for(const op of ['review','reviewFiles','gitReview']){
        await s.do(op);
        assert.deepEqual(s.events.at(-1).locations,s.reviewLocations);
        assert.match(s.events.at(-1).message,/AI 리뷰 원문/);
        assert(!JSON.stringify(s.packets).includes('local_only_proof'));
        assert.equal(s.edits,0);
    }
});
test('denial, stale material and trust revocation prevent review transmission',async t=>{
    const s=fixture(t);
    await s.do('modelStart');
    const count=s.packets.length;
    s.refuse='이번 한 번 전송';
    await s.do('gitReview');
    s.refuse='';
    s.onDialog=()=>s.changedReview=true;
    await assert.rejects(s.do('reviewFiles'),/변경/);
    s.changedReview=false;
    s.onDialog=()=>s.work.isTrusted=false;
    await assert.rejects(s.do('gitReview'));
    assert.equal(s.packets.length,count);
});
test('dirty selected files, oversize selections and a stopped session block reviews',async t=>{
    const s=fixture(t);
    await s.do('modelStart');
    const count=s.packets.length;
    s.doc.isDirty=true;
    await assert.rejects(s.do('reviewFiles'),/저장/);
    s.doc.isDirty=false;
    s.extraPaths=true;
    await assert.rejects(s.do('reviewFiles'),/6개/);
    s.extraPaths=false;
    s.onDialog=()=>s.ai.stop();
    await assert.rejects(s.do('gitReview'));
    assert.equal(s.packets.length,count);
});
test('current proposal is available to offline explanation only while it is valid',async t=>{
    const s=fixture(t);
    await proposal(s);
    const count=s.packets.length;
    const scope=await s.ai.proposalScope();
    assert.equal(scope.after,s.after);
    assert.equal(scope.area,'proposal');
    assert.equal(s.packets.length,count);
    s.diskChanged=true;
    await assert.rejects(s.ai.proposalScope());
    s.diskChanged=false;
    s.ai.stop();
    await assert.rejects(s.ai.proposalScope());
});
test('diff hunk picker uses zero-based hunk ID and refuses a changed editor',async()=>{
    const {explainChange}=require('../dist/winReview');
    const scope={area:'staged',folder:'D:\\demo',paths:['source.py'],token:'x'};
    const hunks=[{new_start:1,new_end:1},{old_start:3,old_end:3}];
    const api={workspace:{textDocuments:[]},window:{showQuickPick:async rows=>rows[1]}};
    const native={call:async args=>args.op==='diffPlan'?{hunks,identity:'k',left:'x\ny\nz',right:'abc'}:args};
    const {result}=await explainChange(api,native,scope,'why','advanced',()=>{});
    assert.deepEqual(result,{...scope,op:'explainDiff',identity:'k',hunk:1,text:'why',level:'advanced'});
    api.window.showQuickPick=async rows=>{
        api.workspace.textDocuments.push({isDirty:true,uri:{scheme:'file',fsPath:'D:\\demo\\source.py'}});
        return rows[0];
    };
    await assert.rejects(explainChange(api,native,scope,'','brief',()=>{}),/저장/);
});
