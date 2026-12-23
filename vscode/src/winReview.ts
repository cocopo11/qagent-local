import type * as VS from 'vscode';
import {Native,relative,Row} from './winHost';

type API=typeof VS;
export type Scope={area:string,paths:string[],folder:string,token?:string,stamp?:string,after?:string};
type Guard=()=>void;

export function saved(v:API,scope:Scope){
    const chosen=new Set(scope.paths.map(k=>k.toLowerCase()));
    if(v.workspace.textDocuments.some(d=>{
        const path=d.isDirty&&d.uri.scheme==='file'&&relative(scope.folder,d.uri.fsPath);
        return path&&chosen.has(path.toLowerCase());
    }))throw Error('검토할 Python 파일을 먼저 저장하세요.');
}

export async function chooseScope(v:API,native:Native,folder:string,kind:string,check:Guard):Promise<Scope|undefined>{
    const win=v.window,git=kind==='whyGit'||kind==='gitReview';
    let area='files';
    if(git){
        const choice=await win.showQuickPick([
            {label:'스테이징 전',description:'INDEX → 저장한 작업 파일',area:'unstaged'},
            {label:'스테이징됨',description:'HEAD → INDEX',area:'staged'}
        ],{title:'Git 변경 영역 · 현재 색인에 있는 Python 파일만 비교',ignoreFocusOut:true});
        check();
        if(!choice)return;
        area=choice.area;
    }
    const index=await native.call({op:'scope',folder,area});
    check();
    const review=kind==='reviewFiles'||kind==='gitReview';
    const choices:string[]=review?index.reviewable:index.paths;
    if(!choices.length)throw Error(git?'선택한 영역에 비교 가능한 Python 변경이 없습니다. 미추적·삭제 파일은 제외합니다.':'선택할 수 있는 Python 파일이 없습니다.');
    const paths:string[]=[];
    if(review){
        const picked=await win.showQuickPick(choices,{title:git?'Git 변경 리뷰 · 선택한 파일의 패치만 전송':'여러 파일 리뷰 · 선택한 파일 전체 전송',
            canPickMany:true,placeHolder:'최대 6개 · 요청 16,000바이트 이내 · 전송 전 미리보기와 승인 필요',ignoreFocusOut:true});
        check();
        if(!picked?.length)return;
        if(picked.length>6)throw Error('한 번에 최대 6개 파일을 검토할 수 있습니다.');
        paths.push(...picked);
    }else{
        if(!git&&choices.length<2)throw Error('비교할 Python 파일이 두 개 이상 필요합니다.');
        for(const title of git?['변경 이유를 볼 파일']:['비교 기준 파일 · 왼쪽','변경을 설명할 파일 · 오른쪽']){
            const picked=await win.showQuickPick(choices.filter(k=>!paths.includes(k)),{title,ignoreFocusOut:true});
            check();
            if(!picked)return;
            paths.push(picked);
        }
    }
    const result=kind==='whyDiff'?{folder,area:'pair',paths,stamp:index.stamp}:{folder,area,paths,token:index.token};
    saved(v,result);
    return result;
}

const span=(h:Row,key:string)=>{
    const a=h[key+'_start'],b=h[key+'_end'];
    return !a?'없음':a===b?'L'+a:'L'+a+'–'+b;
};

export async function explainChange(v:API,native:Native,scope:Scope,text:string,level:string,check:Guard){
    const guard=()=>{check();saved(v,scope);};
    guard();
    const plan=await native.call({op:'diffPlan',...scope});
    guard();
    const before=plan.left.split('\n'),after=plan.right.split('\n');
    const hunks:(VS.QuickPickItem & {index:number})[]=plan.hunks.map((h:Row,index:number)=>({
        index,label:(index+1)+'. '+plan.before+' '+span(h,'old')+' → '+plan.after+' '+span(h,'new'),
        description:String(h.new_start?after[h.new_start-1]:before[h.old_start-1]).trim().slice(0,100)
    }));
    const choice=hunks.length===1?hunks[0]:await v.window.showQuickPick(hunks,
        {title:'설명할 변경 구간 선택',ignoreFocusOut:true});
    guard();
    if(!choice)return;
    const result=await native.call({op:'explainDiff',...scope,identity:plan.identity,hunk:choice.index,text,level});
    guard();
    return {plan,result,index:choice.index};
}
