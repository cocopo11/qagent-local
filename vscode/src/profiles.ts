import {lstat,realpath,access} from 'node:fs/promises';
import {constants} from 'node:fs';
import {Row,id} from './core';

export type Entry={id:string,label:string,profile:Row,assets?:Row};
export type Library={entries:Entry[],last?:string};
export function store(lib:Library,entry:Entry,remove=false):Library{
    const entries=lib.entries.filter(e=>e.id!==entry.id);
    if(!remove){
        if(!/^[\p{L}\d _.-]{1,48}$/u.test(entry.label)||!entry.label.trim()||/sk-|token|secret/i.test(entry.label))
            throw Error('프로필 이름은 인증 정보 없이 1~48자로 작성하세요.');
        if(entries.some(e=>e.label===entry.label))throw Error('이미 사용 중인 프로필 이름입니다.');
        if(entries.length>=30)throw Error('프로필 최대 30개');
        entries.push(entry);
    }
    return {entries,last:remove?(lib.last===entry.id?undefined:lib.last):entry.id};
}
export function restored(lib:Library){
    return lib.entries.find(e=>e.id===lib.last&&['cpu','gpu','openai','compatible'].includes(e.profile.name));
}
export async function checkAsset(file:string,key:string,root:string){
    if(!file.startsWith('/')||file.startsWith(root+'/')||file.includes('\n')||await realpath(file)!==file||
        !(await lstat(file)).isFile()||(key!=='binary'&&!file.toLowerCase().endsWith('.gguf')))
        throw Error('프로젝트 밖의 실제 파일을 선택하세요. 모델과 어댑터는 GGUF가 필요합니다.');
    if(key==='binary')await access(file,constants.X_OK);
}
export function splitPaths(file:string){
    const match=/^(.+)-(\d{5})-of-(\d{5})(\.gguf)$/i.exec(file);
    if(!match){
        if(/-\d+-of-/i.test(file.split('/').pop()!))throw Error('조각 이름 확인');
        return [file];
    }
    const total=Number(match[3]);
    if(match[2]!=='00001'||total<2||total>256)throw Error('분할 GGUF 첫 조각을 선택하세요.');
    return Array.from({length:total},(_,i)=>match[1]+'-'+String(i+1).padStart(5,'0')+'-of-'+match[3]+match[4]);
}
export type Probe=(size:number,context:number,pinned:boolean)=>Promise<Row>;
export async function configure(name:string,root:string,prior?:Entry,selected?:Row,probe?:Probe):Promise<Entry|undefined>{
    const win=(await import('vscode')).window,prev=prior?.profile;
    const ask=async(title:string,value='')=>win.showInputBox({title,value,ignoreFocusOut:true});
    if(!prior&&name==='compatible'){
        const choice=await win.showQuickPick(['내 컴퓨터의 llama.cpp','고급 설정 · 호환 서버 주소와 기능 지정'],{title:'기존 서버 연결'});
        if(!choice)return;
        if(choice==='내 컴퓨터의 llama.cpp'){
            const model=await ask('서버에 표시된 모델 ID','Qwen4-35B-A3B-UD-Q4_K_XL');
            if(!model)return;
            const port=await win.showInputBox({title:'로컬 서버 포트',value:'8080',
                validateInput:x=>/^\d{1,5}$/.test(x)&&+x>0&&+x<65536?undefined:'1~65535 포트'});
            if(!port)return;
            const profile={name,model,endpoint:'http://127.0.0.1:'+Number(port)+'/v1/chat/completions',length:16384,stream:true,schema:true};
            if(await win.showInformationMessage('기존 서버 설정을 저장할까요?',{modal:true,
                detail:profile.endpoint+' · '+model+' · 문맥 16384 · 스트리밍과 JSON Schema 사용. 지원 조건이 다르면 고급 설정을 사용하세요. 서버 프로세스는 관리하지 않습니다.'},'저장')!=='저장')return;
            return {id:id(),label:'로컬 서버 '+Number(port),profile};
        }
    }
    const label=await ask('이 프로젝트의 프로필 이름 · 인증 정보 입력 금지',prior?.label||(selected?'Qwen4 '+name:name));
    if(!label)return;
    const profile:Row={name};
    const assets:Row={};
    const local=name==='cpu'||name==='gpu';
    if(local){
        profile.endpoint='http://127.0.0.1:8080/v1/chat/completions';
        const choose=async(key:string,title:string)=>{
            const picked=await win.showOpenDialog({title,canSelectFiles:true,canSelectFolders:false,canSelectMany:false,
                filters:key==='binary'?undefined:{GGUF:['gguf']}});
            if(!picked?.length||picked[0].scheme!=='file')return false;
            const path=picked[0].fsPath;
            await checkAsset(path,key,root);
            const source=await ask(title+' · 배포처 이름 (인증 정보 제외)',key==='binary'?'llama.cpp':'');
            if(!source)return false;
            const version=await ask(title+' · 버전',key==='binary'?'b13435':'');
            if(!version)return false;
            if(![source,version].every(s=>/^[\p{L}\d ._-]{1,90}$/u.test(s)&&!/sk-|secret|token/i.test(s)))
                throw Error('출처와 버전에 주소나 인증 값을 쓰지 마세요.');
            const sha256=await win.showInputBox({title:title+' · 신뢰한 배포처의 SHA-256',prompt:'기본 해시는 Linux b13435 검증본 전용입니다. 라이브러리도 신뢰할 수 있어야 합니다.',
                value:key==='binary'&&version==='b13435'?'c08015d38477f5882eae83a6e7448c3e932d262f1e654396176601efb2100b9a':'',validateInput:v=>/^[0-9a-f]{64}$/i.test(v)?undefined:'16진수 64자 필요'});
            if(!sha256)return false;
            assets[key]={path,source,version,sha256:sha256.toLowerCase()};
            if(key==='gguf'){
                const paths=splitPaths(path),shards=[];
                let bytes=(await lstat(path)).size;
                const seen=new Set([assets[key].sha256]);
                for(const part of paths.slice(1)){
                    await checkAsset(part,key,root);
                    const h=await win.showInputBox({title:part.split('/').pop()+' · 배포처 SHA-256',validateInput:v=>/^[0-9a-f]{64}$/i.test(v)&&!seen.has(v.toLowerCase())?undefined:'중복 없는 SHA-256 필요'});
                    if(!h)return false;
                    seen.add(h.toLowerCase());
                    bytes+=(await lstat(part)).size;
                    shards.push({path:part,sha256:h.toLowerCase()});
                }
                Object.assign(assets[key],{shards,bytes});
                await win.showInformationMessage('GGUF '+paths.length+'개 · '+bytes.toLocaleString()+' bytes · 서버 시작 전 전체 검증');
            }
            return true;
        };
        const mode=prior?.assets?await win.showQuickPick(['기존 파일 유지','파일 다시 선택'],{title:'모델 리소스'}):'파일 다시 선택';
        if(!mode)return;
        if(mode==='기존 파일 유지')Object.assign(assets,prior!.assets);
        else{
            if(!await choose('binary','신뢰한 llama-server 실행 파일'))return;
            if(selected)assets.gguf=selected;
            else if(!await choose('gguf','내 GGUF 파일'))return;
            const summary=assets.gguf;
            const confirmed=await win.showInformationMessage('로컬 파일 설정을 계속할까요?',{
                modal:true,detail:[summary.owner||'사용자 모델',summary.path,summary.source+' · '+summary.version,
                    (summary.shards.length+1)+'개 · '+summary.bytes.toLocaleString()+' bytes',
                    '이 단계에서는 파일 정보만 기록합니다. 실행 전 전체 해시를 검증하세요.'].join('\n')
            },'계속');
            if(confirmed!=='계속')return;
            const adapter=await win.showQuickPick(['어댑터 없음','GGUF 어댑터 선택 (로드 미검증)'],{title:'추가 어댑터'});
            if(!adapter||adapter!=='어댑터 없음'&&!await choose('adapter','어댑터'))return;
        }
    }else if(name==='compatible'){
        profile.endpoint=await ask('Chat Completions 전체 URL · 127.0.0.1 또는 HTTPS · 인증 값 제외',prev?.endpoint);
        if(!profile.endpoint)return;
    }
    profile.model=await ask('모델 ID · API 키를 입력하지 마세요',prev?.model||(selected?'Qwen4-35B-A3B-UD-Q4_K_XL':''));
    if(!profile.model)return;
    const size=await win.showInputBox({title:'모델 문맥 길이 · 요청당 최대 32768 사용',value:String(prev?.length??(selected?16384:8192)),
        validateInput:x=>Number.isInteger(+x)&&+x>=1024&&+x<=262144?undefined:'1024~262144 정수 필요'});
    if(!size)return;
    profile.length=Number(size);
    if(name==='gpu'){
        const recommendation=probe?await probe(assets.gguf.bytes,profile.length,!!assets.gguf.owner):undefined;
        const layers=await win.showInputBox({title:'GPU offload 레이어 수 · 1~1000',ignoreFocusOut:true,
            prompt:recommendation?.reason||'장치 미확인 · 보수적인 시작값입니다. 실행 가능 여부는 별도 확인하세요.',
            value:String(prev?.offload||recommendation?.offload||1),
            validateInput:v=>/^\d+$/.test(v)&&+v>=1&&+v<=1000?undefined:'CPU 전용으로 쓰려면 CPU 프로필을 선택하세요.'});
        if(!layers)return;
        profile.offload=Number(layers);
    }
    for(const [key,title,fallback,low,high] of [
        ['why_output','설명 출력 토큰 상한',768,96,4096],
        ['timeout','전체 응답 제한 시간(초)',240,1,600],
        ['first_timeout','스트리밍 첫 토큰 제한 시간(초)',60,1,600]
    ] as const){
        const max=key==='first_timeout'?profile.timeout:high;
        const v=await win.showInputBox({title,value:String(Math.min(prev?.[key]??fallback,max)),
            validateInput:x=>Number.isInteger(+x)&&+x>=low&&+x<=max?undefined:low+'~'+max+' 정수 필요'});
        if(!v)return;
        profile[key]=Number(v);
    }
    const features=await win.showQuickPick(['stream','schema'].map(label=>({label,picked:prev?.[label]??local,
        description:label==='stream'?'SSE 스트리밍':'JSON Schema · 리뷰와 편집에 필요'})),{canPickMany:true,title:'해당 모델이 지원하는 기능만 선택'});
    if(!features)return;
    for(const key of ['stream','schema'])profile[key]=features.some(x=>x.label===key);
    return {id:prior?.id||id(),label,profile,assets:local?assets:undefined};
}

// Only for resources returned by the built-in catalog. The engine rechecks every file at launch.
export function recommended(row:Row,hardware:Row,runtime:Row):Entry|undefined{
    const gguf=row.cache||row.installed;
    if(!runtime.compatible||!runtime.binary||!gguf||hardware.offload!==99||
       !String(hardware.gpu).includes('RTX 5090')||hardware.available<11000||hardware.free<27000||
       gguf.version!==row.revision||gguf.source!==row.repo||
       row.model!=='Qwen4-35B-A3B-UD-Q4_K_XL'||row.files?.length!==2||
       gguf.shards?.length!==1||gguf.sha256!==row.files[0].sha256||gguf.shards[0].sha256!==row.files[1].sha256)return;
    return {id:id(),label:'Qwen4 35B 추천 설정',assets:{binary:runtime.binary,gguf},
        profile:{name:'gpu',model:row.model,endpoint:'http://127.0.0.1:8080/v1/chat/completions',
            length:16384,offload:99,stream:true,schema:true,why_output:768,timeout:240,first_timeout:60}};
}
