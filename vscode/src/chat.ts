declare function acquireVsCodeApi():{postMessage(m:unknown):void};
(()=>{
    type Row=Record<string,any>;
    const api=acquireVsCodeApi();
    const el=(key:string)=>document.getElementById(key)!;
    const input=el('text') as HTMLTextAreaElement;
    const mode=el('mode') as HTMLSelectElement;
    const feed=el('thread'),scroll=el('scroll');
    let follow=true,busy=false,connected=false;
    const send=(msg:Row)=>api.postMessage(msg);
    function make<K extends keyof HTMLElementTagNameMap>(tag:K,text='',cls=''){
        const item=document.createElement(tag);
        item.textContent=text;item.className=cls;
        return item;
    }
    function button(text:string,fn:()=>void,cls=''){
        const item=make('button',text,cls);
        item.addEventListener('click',fn);
        return item;
    }
    const command=(name:string)=>send({type:'command',name});
    document.querySelectorAll<HTMLButtonElement>('[data-cmd]').forEach(b=>b.onclick=()=>command(b.dataset.cmd!));
    const scrollToEnd=()=>{if(!el("intro").hidden)scroll.scrollTop=0;else if(follow)scroll.scrollTop=scroll.scrollHeight;};
    scroll.addEventListener('scroll',()=>{
        follow=!el("intro").hidden||scroll.scrollHeight-scroll.scrollTop-scroll.clientHeight<40;
        el('jump').hidden=follow;
    });
    el('jump').onclick=()=>{follow=true;scrollToEnd();el('jump').hidden=true;};
    el('seed').onclick=()=>{mode.value='refactor';input.value='공개 API를 유지하면서 중복을 줄이고 읽기 쉽게 정리해줘.';input.focus();};
    let needsModel=false;
    function guide(){
        el('needModel').hidden=!(needsModel&&!['why','search','callers','plan'].includes(mode.value));
    }
    mode.onchange=()=>{guide();input.placeholder=mode.value==='callers'?'함수 이름을 입력하세요 (예: service.inc)':mode.value==='search'?'찾을 문자열을 입력하세요':'코드에 대해 질문하세요';};
    const submit=()=>{
        if(!el('needModel').hidden){openManager();return;}
        if(!connected){command('openFolder');return;}
        const text=input.value.trim();
        if(busy||!text)return;
        follow=true;
        send({type:'submit',text,mode:mode.value});
    };
    el('send').onclick=submit;
    document.addEventListener('keydown',e=>{if(busy&&e.key==='Escape'&&!e.isComposing)command('cancel');});
    input.addEventListener('keydown',e=>{
        if(!e.isComposing && e.key==='Enter'&&(e.ctrlKey||e.metaKey)){e.preventDefault();submit();}
    });
    function location(link:Row,fix=false){
        const b=button(fix?'수정 제안':link.label,()=>send({type:fix?'resolve':'location',ref:link.ref}),fix?'action ref':'link ref');
        b.disabled=!link.enabled;
        return b;
    }
    function code(text:string,language:string,links:Row[]){
        const box=make('div','','code');
        const bar=make('div','','head');
        bar.append(make('strong',language||'코드'));
        const copy=button('복사',async()=>{
            try{await navigator.clipboard.writeText(text);copy.textContent='복사됨';}
            catch{copy.textContent='직접 선택해 복사';}
        });
        if(links.length)bar.append(location(links[0]));
        const pre=make('pre');
        const wrap=button('줄바꿈',()=>{
            const on=pre.classList.toggle('wrap');
            wrap.setAttribute('aria-pressed',String(on));
        });
        wrap.setAttribute('aria-pressed','false');
        pre.tabIndex=0;
        bar.append(wrap,copy);
        const tokens=/(#[^\n]*|\/\/[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\b(?:async|await|from|import|class|def|return|let|const|function|if|else|elif|for|in|try|except|raise|assert|with|None|True|False|int|str|void|new)\b|\b\d+\b)/g;
        for(const [i,word] of text.split(tokens).entries()){
            pre.append(make('span',word,i%2===0?'':/^(#|\/\/)/.test(word)?'comment':/^["']/.test(word)?'string':/^\d/.test(word)?'number':'keyword'));
        }
        box.append(bar,pre);return box;
    }
    function markdown(text:string,links:Row[]=[]){
        const body=make('div','','body');
        const blocks=text.split(/^\s*```[ \t]*([\w.+-]*)[ \t]*\r?\n([\s\S]*?)^```[ \t]*\r?$/gm);
        for(let i=0;i<blocks.length;i+=3){
            const paragraph=make('div');
            for(const [j,word] of blocks[i].split(/(`[^`\n]{1,200}`|\*\*[^*\n]{1,300}\*\*)/g).entries()){
                if(j%2===0)paragraph.append(document.createTextNode(word));
                else if(word[0]==='`')paragraph.append(make('code',word.slice(1,-1)));
                else paragraph.append(make('strong',word.slice(2,-2)));
            }
            body.append(paragraph);
            if(blocks[i+2])body.append(code(blocks[i+2],blocks[i+1],links));
        }
        return body;
    }
    const labels:Record<string,string>={buffer:'버퍼에 적용',previous:'이전 버전 비교',diff:'변경 보기',test:'테스트 실행',fix:'자동 수정',check:'적용 전 검사',apply:'전체 적용',patch:'패치 내보내기',reject:'거절',regenerate:'다시 생성'};
    function proposal(m:Row){
        const v=m.proposal;
        const box=make('section','','panel');
        const action=(name:string,path?:string)=>send({type:'action',name,label:v.label,path});
        box.append(make('strong',v.label+' · 변경 제안'),make('div',v.purpose,'body'));
        const files=make('details');
        files.open=v.files.length<=4;
        files.append(make('summary','변경 파일 '+v.files.length+'개 · Diff 열기'));
        for(const f of v.files){
            const row=button('',()=>action('diff',f.path),'file');
            row.title=f.path;
            row.append(make('span',f.path),make('span','+'+f.added,'plus'),make('span','−'+f.deleted,'minus'));
            files.append(row,make('div',f.reasons.join(' · '),'muted'),button('변경 이유',()=>action('whyProposal',f.path),'action'));
        }
        box.append(files);
        const status=make('p',v.static+' · ','result');
        const test=make('span',m.tested?'검사 '+m.tested:'테스트 미실행');
        test.className=m.tested==='성공'?'plus':m.tested?'warning':'muted';
        test.dataset.proposal=v.label;
        status.append(test);box.append(status);
        for(const warning of v.warnings)box.append(make('div',warning,'warning'));
        const ops=make('div','','actions');
        const primary=m.mode==='ext4'?'apply':m.buffer?'buffer':'patch';
        const more=make('details'),others=make('div','','actions');
        more.append(make('summary','추가 작업'),others);
        for(const key of ['test',primary,'fix','check','previous','patch','regenerate','reject'].filter((v,i,a)=>a.indexOf(v)===i)){
            if(key==='previous'&&v.version===1)continue;
            const target=['test',primary,'fix'].includes(key)?ops:others;
            target.append(button(labels[key],()=>action(key),key===primary?'primary':'action'));
        }
        box.append(ops,more);
        if(m.mode==='patch')box.append(make('p',m.buffer?'Diff 확인 후 버퍼에만 적용 · 직접 저장':'패치 전용 · 원본은 변경하지 않습니다.','muted'));
        return box;
    }
    function results(data:Row){
        const box=make('section','','panel');
        box.append(make('strong',[data.run,data.proposal?.label,'격리 검사'].filter(Boolean).join(' · ')));
        const details=make('details');
        details.append(make('summary','결과 상세'));
        const final=data.results.supplement||data.results.final||data.results.baseline;
        const status=final?.status==='성공'&&!data.verified?'검증 미완료':final?.status;
        if(final)box.append(make('p',(data.verified?'검증 통과 · ':'검토 필요 · ')+status+' · '+final.count+'건 · '+data.elapsed+'초',data.verified?'plus':'warning'));
        const stages:Record<string,string>={baseline:'원본',initial:'최초 제안',final:'최종 제안',supplement:'제안 테스트 포함'};
        for(const [key,value] of Object.entries<Row>(data.results)){
            const ok=value.status==='성공';
            details.append(make('div',stages[key]+'   '+value.status+' · '+value.count+'건',ok?'plus':'warning'));
            if(!ok)details.append(make('div',value.message,'muted'));
            for(const issue of value.problems||[])details.append(make('div',issue.exception||'수집 문제','detail'));
            for(const f of value.failures){
                details.append(make('div',f.test+' · '+f.exception+'\n'+(f.frames||[]).map((x:any[])=>x.join(':')).join(' → '),'detail'));
            }
        }
        const changes:Record<string,string>={regression:'신규 회귀',existing:'기존 실패',fixed:'해결',missing:'누락',skipped:'건너뜀',added:'신규'};
        for(const k of Object.keys(changes)){
            if(data.delta?.[k]?.length)box.append(make('div',changes[k]+' · '+data.delta[k].join(', '),'body'));
        }
        box.append(details);
        if(final?.failures.length){
            box.append(button('실패 원인 분석',()=>send({type:'diagnose',run:data.run}),'action ref'));
        }
        for(const a of data.attempts)box.append(make('p',a.number+'차 수정 · '+(a.adopted?'채택':'미채택')+' · '+a.analysis.plan));
        box.append(make('p',data.reason),make('div','미검증 · '+data.unverified.join(', '),'muted'));
        return box;
    }
    function model(data:Row){
        const box=make('section','','panel');
        box.append(make('strong',data.fixture?'고정 응답 · 설정 보기':data.execution_allowed===false?'모델 실행 금지':data.managed?data.connection:data.configured?(data.connection==='최근 응답 수신'?'최근 응답 수신':'설정 완료 · 연결 미확인'):data.ready?'서버 연결됨':data.loading?'모델 로딩 중':'서버 꺼짐'));
        if(data.execution_reason)box.append(make('p',data.execution_reason,'muted'));
        box.append(button('공급자 선택',()=>command('provider'),'action'),button('전송 철회',()=>command('revoke'),'action'));
        const fields:Row={'공급자':data.provider,'실행 장치':data.device,'연결':data.connection,
            'GPU 레이어 요청':data.offload,'실제 배치':data.actual_offload,'로딩(초)':data.load_seconds,'전송':data.transfer,'대상':data.endpoint,'기능':Object.keys(data.capabilities||{}).filter(k=>data.capabilities[k]).join(', ')||'없음','모델':data.model||data.engine,'엔진':data.runtime,'어댑터':data.adapter,'모델 문맥':data.length,'설명 출력 상한':data.why_output,'첫 토큰(초)':data.first_timeout,'전체(초)':data.timeout,'사용 예산':data.budget,
            '최근 응답':data.recent?.seconds?.toFixed(2)+' s','생성 속도':data.recent?.decode_tps?.toFixed(1)+' tok/s',
            'GPU':data.gpu?data.gpu.used_mib+' / '+data.gpu.total_mib+' MiB':null};
        for(const [key,val] of Object.entries(fields)){
            const row=make('div','','metric');
            row.append(make('span',key),make('span',!val||String(val).startsWith('undefined')?'—':String(val)));
            box.append(row);
        }
        if(data.execution_allowed===true&&(!data.provider||data.managed))box.append(button('서버 시작 · 전환 · 종료',()=>command('switch'),'action'));
        else box.append(button('설치 진단',()=>command('doctor'),'action'));
        return box;
    }
    function why(m:Row){
        const r=m.data,t=r.target,box=make('section','','panel');
        const kinds:Row={fact:'확인 사실',stated:'명시된 기록',inferred:'추론',unknown:'확인 불가'};
        box.append(make('strong','구현 이유 · '+r.level),make('p',t.path+' · '+(t.base?t.base+' → '+t.after+' · 구간 '+(t.hunk+1)+'/'+t.hunks:t.version+' L'+t.start+'–'+t.end),'muted'),
            make('div','정적 분석 · '+r.focus+' · 의미 미검증','muted'));
        const show=(i:Row)=>{
            const row=make('div','','why-item '+(i.kind==='inferred'?'inferred':'observed'));
            row.append(make('strong',kinds[i.kind]+' · '+i.topic+(i.symbol&&i.symbol!=='<module>'?' · '+i.symbol:'')),make('div',i.text,'body'));
            for(const n of i.refs){
                const link=m.links[n];
                row.append(location(link),make('pre',r.links[n].excerpt));
            }
            return row;
        };
        const first=r.items[0];
        box.append(make('strong',kinds[first.kind]+' · '+first.topic),make('p',first.text,'body'));
        const more=make('details','','evidence');
        more.append(make('summary','상세 근거와 대안 · '+r.items.length),show(first));
        for(const i of r.items.slice(1))more.append(show(i));
        box.append(more);
        if(r.budget){
            const b=r.budget;
            box.append(make('p','입력 '+b.cost+' '+b.unit+' · 문맥 '+b.context+' · 설명 출력 설정 '+b.configured+' / 요청 '+b.actual+' · '+b.files.join(', '),'muted'));
        }
        if(r.supplement){
            box.append(make('strong',r.supplement.simulated?'모의 응답 · 실제 추론 없음':'모델 추론 · 의미 미검증'));
            for(const warning of r.supplement.warnings||[])box.append(make('p',warning,'warning'));
            box.append(markdown(r.supplement.text));
        }
        for(const q of r.quiz){
            const d=make('details','','quiz');
            d.append(make('summary','정답과 해설'),make('p',q.answer));
            for(const n of q.refs||[])d.append(location(m.links[n]));
            box.append(make('strong',q.question),d);
        }
        const ops=make('div','','actions');
        const action=(key:string,label:string)=>{
            const b=button(label,()=>send({type:'follow',name:key,ref:m.ref}),'action ref');
            b.disabled=m.expired===true;
            ops.append(b);
        };
        if(t.hunk>0)action('previous','이전 구간');
        if(t.hunk+1<t.hunks)action('next','다음 구간');
        for(const [key,label] of Object.entries({level:'설명 수준',easy:'쉽게 설명',alternatives:'대안 비교',impact:'변경 영향',
            cost:'시간·공간',calls:'관련 코드',tests:'관련 테스트',quiz:'이해도 확인',question:'추가 질문',detail:'모델 상세 요청'}))action(key,label);
        box.append(ops);
        return box;
    }
    function append(m:Row){
        el('intro').hidden=true;
        const a=make('article','',m.role);
        if(m.expired)a.classList.add('expired');
        if(m.role==='user'||m.role==='agent'){
            const label=m.role==='user'?['나',m.title,m.scope]:['QAgent',m.origin||'내장 분석',m.model,m.tokens&&m.tokens+' 토큰'];
            a.append(make('div',label.filter(Boolean).join(' · '),'author'),markdown(m.text,m.links));
            if(m.partial)a.append(make('p','일부 미검토 · 범위를 좁히거나 추가 근거를 확인하세요.','warning'));
            for(const link of m.links||[]){
                const f=link.finding;
                if(!f){a.append(location(link));continue;}
                const confirmed=f.judgment==='verified'&&!!f.proof;
                const severity=['Critical','Major','Minor','Suggestion'].includes(f.severity)?f.severity:'미지정';
                const row=make('section','','panel finding '+(confirmed?severity:'held'));
                row.append(make('span',(confirmed?'계약 위반 확인':'추가 확인 후보')+' · '+severity,'badge'));
                row.append(make('strong',f.summary),
                    location(link),make('pre',f.code),make('p','조건 · '+f.condition),make('p','기대 · '+f.expected),
                    make('p','모델이 주장한 실제 결과 · '+f.actual),make('p','영향 · '+f.impact),make('p','수정 방향 · '+f.fix),
                    make('p','검사 · '+f.test),make('p',f.verification,'muted'));
                if(link.enabled)row.append(button('지적 이유',()=>send({type:'whyReview',ref:link.ref}),'action ref'));
                if(!confirmed)row.append(make('p','반례와 요구사항을 먼저 확인하세요.','muted'));
                else if(link.enabled&&f.proof.version==='WORKTREE')row.append(location(link,true));
                else row.append(make('div','Git 원문 기준 · 작업 트리에서 다시 리뷰하세요.','muted'));
                a.append(row);
            }
        }else if(m.role==='tour'){
            const box=make('section','','panel');
            box.append(make('strong','예제 · 실제 정적 분석 · 모델 미사용'),make('p',m.text));
            for(const item of m.items)box.append(make('p',item.text,'body'));
            for(const link of m.links)box.append(location(link));
            const actions=make('div','','actions');
            if(m.step!=='sampleChange'){
                const first=m.step==='sampleOpen';
                actions.append(button(first?'2. 여러 파일의 중복 처리 보기':'3. 중복도 세도록 바꿔 비교하기',
                     ()=>command(first?'sampleCalls':'sampleChange'),'primary'));
            }else actions.append(button('처음부터 다시 보기',()=>command('sampleOpen'),'action'));
            actions.append(button('시작 화면',()=>command('newChat'),'action'));
            box.append(actions);a.append(box);
        }else if(m.role==='guide'){
            a.append(make('p',m.text),button('모델 설정 보기',openManager,'primary'),
                button('모델 없이 계속',()=>{mode.value='why';guide();input.focus();},'action'));
        }else if(m.role==='why')a.append(make('div','내장 분석 · 코드 근거','author'),why(m));
        else if(m.role==='proposal')a.append(proposal(m));
        else if(m.role==='tests')a.append(results(m.data));
        else if(m.role==='model')a.append(model(m.data));
        else{
            a.append(make('div',m.text,'body'));
            if(m.role==='error')a.append(button('시작 화면',()=>command('newChat'),'action'),button('모델 설정',openManager,'action'),make('p','설치 상태를 먼저 확인하세요. 원문이 변경됐다면 최신 파일에서 다시 요청하세요.','muted'),button('내장 엔진 재설정',()=>command('builtin'),'action'),button('다시 연결',()=>command('reconnect'),'action'),button('설치 진단',()=>command('doctor'),'action'),button('엔진 폴더 선택',()=>command('engine'),'action'));
        }
        feed.append(a);scrollToEnd();
        if(follow&&['why','tour'].includes(m.role))a.scrollIntoView?.({block:'start'});
    }
    function stream(text:string){
        el('stream').hidden=!text;
        el('draft').textContent=text;
        scrollToEnd();
    }
    const selector=el('sample') as HTMLSelectElement;
    const meter=el('meter') as HTMLProgressElement;
    const controls=Array.from(document.querySelectorAll<HTMLButtonElement>('[data-transfer]'));
    const mb=(n:number)=>(n/1048576).toLocaleString('ko-KR',{maximumFractionDigits:2})+' MiB';
    let transferring=false,lastInventory:Row|undefined;
    function asset(action:string){send({type:'asset',key:selector.value,action});}
    function openManager(){
        el('manager').hidden=false;scroll.classList.add('manage');scroll.scrollTop=0;
        el('manage').setAttribute('aria-expanded','true');el('closeManager').focus();
        if(!transferring)asset('status');
    }
    function closeManager(){
        el('manager').hidden=true;scroll.classList.remove('manage');
        el('manage').setAttribute('aria-expanded','false');el('manage').focus();scrollToEnd();
    }
    el('manage').onclick=()=>el('manager').hidden?openManager():closeManager();
    el('closeManager').onclick=closeManager;
    el('startManager').onclick=openManager;
    el('guideModel').onclick=openManager;
    document.querySelectorAll<HTMLButtonElement>('#manager [data-cmd]').forEach(b=>b.addEventListener('click',closeManager));
    selector.onchange=()=>asset('choose');
    for(const b of controls)b.onclick=()=>asset(b.dataset.transfer!);
    function inventory(m:Row){
        const error=m.event==='error';
        if(!error)el('assetError').textContent='';
        if(m.event==='inventory')lastInventory=m;
        if(m.key)selector.value=m.key;
        const row=lastInventory?.rows?.find((r:Row)=>r.key===selector.value);
        const state=row?.status;
        const running=m.event==='progress'||m.event==='start';
        transferring=running&&(!m.action||['install','resume','retry'].includes(m.action));
        const total=m.total||row?.total||1,done=m.done??row?.done??0;
        meter.max=total;meter.value=done;
        const pct=Math.floor(100*done/total);
        el('manage').textContent=transferring?'전송 연습 '+pct+'%':'모델 관리';
        el('assetState').textContent=error?'확인 필요':transferring?'전송 중 · '+pct+'%':running?'확인 중':
            state==='installed'?'설치됨 · SHA-256 일치':state==='paused'?'일시 중지됨':state==='damaged'?'손상 감지':'설치 전';
        el('volume').textContent=mb(done)+' / '+mb(total)+(typeof m.eta==='number'?' · 약 '+Math.ceil(m.eta)+'초 남음':'');
        if(lastInventory&&row){
            el('storage').textContent=lastInventory.folder;
            el('space').textContent='여유 '+mb(lastInventory.free)+' · 필요 '+mb(row.required);
            el('fingerprint').textContent='SHA-256 '+row.sha256;
            el('isolated').textContent='보관 중인 격리 폴더 '+lastInventory.rejected+'개';
            if(state==='damaged')el('assetError').textContent='무결성 검사로 손상본을 격리하거나 재시도하세요.';
            if(row.required>lastInventory.free)el('assetError').textContent='저장 공간이 부족합니다. 폴더를 변경하세요.';
        }
        if(error)el('assetError').textContent=m.message;
        selector.disabled=running;
        const choices=transferring?['pause','cancel']:state==='installed'?['verify','remove']:
            state==='paused'?['resume','cancel']:state==='damaged'?['verify','retry']:error?['retry']:['install'];
        for(const b of controls){
            const k=b.dataset.transfer!;
            const setup=['folder','default','status'].includes(k);
            b.hidden=!setup&&!choices.includes(k);
            b.disabled=running&&!['pause','cancel'].includes(k)||(!setup&&!transferring&&!row)||
                (!!row&&row.required>lastInventory?.free&&['resume','retry','install'].includes(k));
        }
    }
    window.addEventListener('message',({data:m})=>{
        switch(m.type){
            case 'assets':inventory(m);break;
            case 'openAssets':openManager();break;
            case 'thread':
                feed.replaceChildren();follow=true;el('intro').hidden=false;m.messages.forEach(append);stream(m.draft);break;
            case 'append':if(m.message.role==='user'){input.value='';follow=true;}append(m.message);break;
            case 'delta':
                el('stream').hidden=false;el('draft').append(document.createTextNode(m.text));scrollToEnd();break;
            case 'installProgress':{
                el('download').hidden=false;
                const meter=el('downloadMeter') as HTMLProgressElement;
                meter.max=m.total;meter.value=m.done;
                el('downloadInfo').textContent=m.label+' · '+mb(m.done)+' / '+mb(m.total)+' · 남음 '+mb(m.total-m.done)+
                    (m.rate>0? ' · '+mb(m.rate)+'/초 · 약 '+Math.ceil(m.eta)+'초':' · 속도 측정 중');
                el('pauseDownload').textContent=m.label==='GGUF'?'일시 중지':'설치 중단';
                break;
            }
            case 'end':el('download').hidden=true;stream('');break;
            case 'tested':
                feed.querySelectorAll<HTMLElement>('[data-proposal]').forEach(x=>{
                    if(x.dataset.proposal===m.label){
                        x.textContent='검사 '+m.status;
                        x.className=m.status==='성공'?'plus':'warning';
                    }
                });break;
            case 'stale':
                feed.querySelectorAll<HTMLElement>('[data-proposal]').forEach(x=>{x.textContent='재검토 필요';x.className='warning';});
                feed.querySelectorAll<HTMLButtonElement>('.ref').forEach(b=>{b.disabled=true;b.title='원문 변경 또는 문맥 만료';});
                feed.querySelectorAll<HTMLElement>('.tests,.why').forEach(x=>x.classList.add('expired'));break;
            case 'header':{
                connected=m.connected;busy=m.busy;
                el('project').textContent=m.project||'QAgent Local';
                const engine=m.model.engine;
                const locked=m.model.execution_allowed===false,fixture=!!m.model.fixture||['fixture','mock'].includes(m.model.provider);
                needsModel=!fixture&&(locked||(!m.model.ready&&!m.model.can_request));
                guide();
                el('basic').hidden=!connected;
                document.querySelectorAll<HTMLElement>('#intro .primaryset,#health,#intro [data-cmd="doctor"]').forEach(x=>x.hidden=!connected);
                el('pickProject').hidden=connected;
                el('tourAgain').hidden=!m.introduced;
                el('firstSteps').hidden=!!m.introduced;
                el('executionState').textContent='실행 권한 · '+(fixture?'모의 실행 잠금':m.permissionState||'차단');
                el('currentModel').textContent=[m.savedModel||m.model.model||'내장 분석',
                    fixture?'시뮬레이션':!connected?'엔진 연결 대기':locked?'오프라인 · 모델 미사용':m.model.connection||'연결 미확인'].join(' · ');
                el('model').textContent=!connected?'기본 모드 · 폴더 열기 전':fixture?'고정 응답 · 설정 보기':locked?(m.model.provider||'로컬')+' · 모델 실행 금지':m.model.managed?m.model.connection:m.model.configured?(['최근 응답 수신','모델 ID 확인됨'].includes(m.model.connection)?m.model.connection:'설정 완료 · 연결 미확인'):m.model.ready?'● '+(engine==='llama'?'llama.cpp':engine)+' · '+Math.round(m.model.length/1024)+'K':m.model.loading?'◌ 로딩 중':'○ 서버 꺼짐';
                if(!fixture&&m.model.model&&m.model.length)el('model').textContent+=' · '+m.model.model+' · '+m.model.length;
                el('model').classList.toggle('online',!!m.model.ready&&!fixture);
                el('model').title=m.model.execution_reason||'모델 정보';
                el('source').hidden=!connected;
                el('source').className=fixture?'simulation':'';
                el('source').textContent=fixture?'시뮬레이션 · 실제 AI 추론 없음':locked?'오프라인 · 내장 분석':m.model.configured?'사용자 설정':'로컬 환경';
                el('policy').textContent=fixture?'':m.model.endpoint?'전송 전 별도 동의 · '+m.model.model:locked?'로컬 검색 · 구현 이유 · 수정 계획':'';
                el('switch').hidden=m.model.execution_allowed!==true||!!m.model.provider&&!m.model.managed;
                el('checks').textContent=m.health||'연결 확인 중';
                el('welcome').textContent=m.setup?'QAgent 엔진 연결':connected?'코드에서 시작하기':'QAgent Local 시작하기';
                el('welcomeBody').textContent=m.setup?
                    '신뢰하는 QAgent 0.21 폴더를 선택하세요. 이 프로젝트에만 경로를 기억하고 모델은 자동으로 시작하지 않습니다.':connected?m.host+' · '+(fixture?'합성 프로젝트에서 제안과 테스트를 체험하세요.':locked?
                    'Python 함수에 커서를 놓고 구현 이유를 확인하세요. 모델 없이도 검색과 수정 계획을 사용할 수 있습니다.':'파일을 선택하고 한국어로 요청하세요.'):
                    m.guide||'폴더가 없어도 예제에서 첫 설명을 확인할 수 있습니다.';
                document.querySelectorAll<HTMLElement>('#intro [data-cmd="engine"]').forEach(x=>x.hidden=connected);
                document.querySelectorAll<HTMLElement>('#intro [data-cmd="explain"],#intro [data-cmd="gitReview"],#seed').forEach(x=>x.hidden=!connected||locked&&!fixture);
                document.querySelectorAll<HTMLElement>('#intro [data-cmd="index"]').forEach(x=>x.hidden=!connected);
                document.querySelectorAll<HTMLElement>('#intro [data-cmd="doctor"]').forEach(x=>x.hidden=!connected||!!m.setup);
                el('switch').textContent=m.model.ready?'서버 관리':'서버 시작';
                el('send').hidden=busy;el('stop').hidden=!busy;
                el('send').textContent=connected?'보내기 ↑':'폴더 열기';
                el('progress').textContent=busy?(m.progress||'처리 중')+' · Esc로 중단':'';
                feed.setAttribute('aria-busy',String(!!busy));
                el('support').textContent=m.canBuffer?'Windows · 버퍼 또는 패치':m.mode==='patch'?'패치 전용':m.mode==='ext4'?'ext4 · 승인 후 적용':'로컬 전용';
                document.querySelectorAll<HTMLElement>('.hint [data-cmd]').forEach(x=>x.hidden=m.mode!=='ext4');
                const chips=el('chips');chips.replaceChildren();
                const current=m.current;
                for(const p of new Set<string>([current.path,...m.files].filter(Boolean))){
                    const suffix=p===current.path?(current.range?' L'+current.range.join('–'):'')+(current.dirty?' · 미저장':''):'';
                    const b=button('',()=>send({type:'remove',path:p}),'chip');
                    b.append(make('span',p===current.path?'현재':'첨부'),make('span',p),make('span',suffix+' ×'));
                    b.title='문맥에서 제거 · '+p;chips.append(b);
                }
                break;
            }
        }
    });
    send({type:'ready'});
})();
