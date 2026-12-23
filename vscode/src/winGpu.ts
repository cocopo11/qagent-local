import type {Row} from './winHost';

// Display only locally defined labels and bounded aggregate values.
const reasons:Record<string,string>={
    lock:'기본 WSL2의 GPU 공유 잠금을 다른 작업이 사용 중입니다.',
    wsl:'기본 WSL2의 잠금을 확보할 수 없습니다. 배포판과 일반 사용자 계정을 확인하세요.',
    other:'WSL2에서 다른 모델 또는 학습 작업을 감지했습니다.',
    scan:'WSL2에서 다른 작업을 확인하지 못했습니다. pgrep 설치 상태를 확인하세요.',
    lost:'공유 잠금이 해제되어 중단했습니다.',
    device:'단일 RTX 5090과 드라이버를 확인하세요.',
    smi:'Windows System32의 nvidia-smi에서 응답을 받지 못했습니다.',
    unreadable:'그래픽 카드의 자원 값을 확인할 수 없습니다.',
    appQuery:'계산 프로세스 목록을 확인할 수 없습니다.',
    system:'시스템 메모리나 디스크 여유 공간을 확인할 수 없습니다.',
    permission:'진단 권한을 다시 확인하세요.',
    oom:'CUDA 메모리 할당에 실패해 QAgent가 시작한 서버를 종료했습니다. GPU 메모리 여유를 확인한 뒤 다시 시작하세요.',
    free:'여유 VRAM이 27,000 MiB보다 적습니다.',
    used:'VRAM 사용량이 5,500 MiB 이상입니다.',
    util:'GPU 사용률이 20% 이상입니다.',
    ram:'가용 RAM이 11,000 MiB보다 적습니다.',
    disk:'설치 드라이브 여유 공간이 15 GiB 이하입니다.'
};
const notes:Record<string,string>={
    wddm:'단일 WDDM 장치를 확인하지 못했습니다.',
    xml:'드라이버의 프로세스 유형을 읽지 못했습니다.',
    lists:'계산 목록과 프로세스 유형을 대조하지 못했습니다.',
    types:'분류할 수 없는 프로세스 유형이 있습니다.',
    identity:'일부 프로세스의 생성 시각을 확인할 수 없습니다.',
    changed:'관측 중 장치나 프로세스가 바뀌었습니다.',
    adapter:'대상 GPU와 Windows 엔진을 연결할 수 없습니다.',
    mapping:'엔진 이름의 형식을 확인할 수 없습니다.',
    counter:'Windows GPU 성능 카운터를 읽지 못했습니다.',
    coverage:'계산·CUDA 엔진 표본이 부족합니다. 그래픽 엔진의 사용률로 계산 활동을 판단할 수 없습니다.',
    quality:'성능 카운터 표본이 유효하지 않습니다.'
};
function valid(b:unknown):asserts b{
    if(!b)throw Error('GPU 판정 자료가 불완전합니다. 다시 확인하세요.');
}
function number(n:unknown,limit=Number.MAX_SAFE_INTEGER):number{
    valid(typeof n==='number'&&Number.isSafeInteger(n)&&n>=0&&n<=limit);
    return n;
}
function label(labels:Record<string,string>,key:unknown){
    valid(typeof key==='string'&&Object.hasOwn(labels,key));
    return labels[key];
}
const amount=(v:unknown)=>number(v).toLocaleString('ko-KR');

const engineNames:Record<string,string>={
    compute:'Compute',cuda:'CUDA','3d':'3D',copy:'복사',videodecode:'영상 디코딩',videoencode:'영상 인코딩',
    videoprocessing:'영상 처리',overlay:'오버레이',security:'보안',crypto:'암호 처리',vr:'VR',
    other:'기타',unknown:'분류 불가',unconfirmed:'계산 유형 미확인'
};

function engineSummary(r:Row){
    const e=r.engines;
    valid(r.samples===3&&e&&e.families&&typeof e.families==='object'&&!Array.isArray(e.families));
    const identified=number(e.identified,r.apps),mapped=number(e.mapped,identified);
    const labels:string[]=[];
    let total=0,targets=0,compute=0,linked=0,errors=0,pairs=0;
    for(const [kind,group] of Object.entries(e.families as Record<string,Row>)){
        const name=label(engineNames,kind);
        valid(group&&typeof group==='object');
        const rows=number(group.rows,2000000),subset=number(group.targets,rows);
        const bad=number(group.badStatus,subset)+number(group.badValue,subset)+number(group.duplicates,subset);
        const paired=number(group.paired,subset);
        valid(bad+paired*2<=subset&&number(group.nodes,rows)>0);
        number(group.busy,paired);
        total+=rows;
        targets+=subset;
        errors+=bad;
        if(kind==='compute'||kind==='cuda'){
            compute+=rows;
            linked+=subset;
            pairs+=paired;
        }
        labels.push(name+' '+group.nodes+'개');
    }
    valid(total>0&&mapped>0&&targets>=mapped);
    if(r.activity==='quiet'||r.activity==='observed')valid(pairs>=r.apps&&mapped===r.apps);
    const lines=['Windows 엔진 · '+labels.join(' · '),
        '같은 GPU에서 확인한 대상 '+mapped+'/'+r.apps+'개 · 대상 표본 '+targets+'건 중 오류·중복 '+errors+'건'];
    if(r.note==='coverage'){
        if(!compute){
            lines.push('대상 GPU의 두 관측 구간에 Compute 또는 CUDA로 식별되는 엔진이 없었습니다.');
        }else if(!linked){
            lines.push('계산 엔진은 보이지만 대상 프로세스에 해당하는 계산 표본이 없습니다.');
        }else{
            lines.push('일부 대상에서 두 구간의 계산 표본을 모두 확보하지 못했습니다.');
        }
    }
    return lines;
}

export function gpuNotice(r:Row,diagnostic:boolean){
    valid(r&&Array.isArray(r.reasons)&&r.reasons.length<=12);
    const time=new Date(number(r.at,9999999999)*1000).toLocaleString('ko-KR');
    const lines=[(diagnostic?'GPU 점유 진단':r.reasons.includes('oom')?'GPU 실행 중단':'GPU 실행 차단')+' · '+time];
    valid(diagnostic||r.reasons.length);
    for(const reason of r.reasons)lines.push(label(reasons,reason));
    if(r.free!==undefined||diagnostic){
        const apps=number(r.apps);
        lines.push('여유 VRAM '+amount(r.free)+' MiB · 사용 '+amount(r.used)+' MiB',
            'GPU 사용률 '+number(r.util,100)+'% · 계산 목록 '+apps+'개',
            '가용 RAM '+amount(r.ram)+' MiB · 디스크 여유 '+amount(r.diskMiB)+' MiB');
        if(apps)lines.push('계산 목록 개수는 참고용입니다. 다른 작업과 GPU 메모리를 함께 사용할 수 있습니다.');
    }
    if(diagnostic){
        valid(r.samples===0||r.samples===3);
        if(r.types){
            const t=r.types;
            lines.push('계산 전용 '+number(t.compute)+' · MPS '+number(t.mps)+' · 계산 및 그래픽 '+number(t.mixed)
                +' · 그래픽 전용 '+number(t.graphics)+' · 기타 '+number(t.unknown));
        }
        if(r.engines!==undefined)lines.push(...engineSummary(r));
        if(r.covered!==undefined){
            const covered=number(r.covered,r.apps),active=number(r.active,covered);
            const summary='계산 엔진 표본을 확인한 프로세스 '+covered+'/'+r.apps+'개';
            lines.push(r.activity==='unknown'?summary:summary+' · 활동 관측 '+active+'개');
        }
        switch(r.activity){
            case 'observed':
            case 'quiet':
                valid(r.samples===3&&r.apps>0&&r.types&&r.covered===r.apps&&
                    (r.activity==='observed'?r.active>0:r.active===0));
                lines.push(r.activity==='observed'?'약 2초 동안 계산 엔진 활동을 감지했습니다.':
                    '약 2초 동안 계산 엔진 활동을 감지하지 못했습니다. 다른 작업이 쉬고 있을 수 있습니다.');
                break;
            case 'empty':
                valid(r.apps===0&&r.types&&r.samples===0);
                lines.push('계산 목록이 비어 있어 엔진 표본 수집을 생략했습니다.');
                break;
            case 'unknown':
                lines.push('활동 판정 불가 · '+label(notes,r.note));
                if(r.note==='coverage'||r.note==='identity')
                    lines.push('다른 작업이 GPU를 사용 중일 수 있습니다.');
                break;
            default:valid(false);
        }
        lines.push('진단만 완료했습니다. 모델을 시작할 때 권한과 점유 상태를 다시 확인합니다.');
    }
    return lines.join('\n');
}
