import * as vs from 'vscode';
import {constants} from 'node:fs';
import {open,realpath} from 'node:fs/promises';
import {Event,Proposal,Row,Snapshot,bufferTarget,documentInfo,hash} from './core';

const win=vs.window,ws=vs.workspace;

export function autoSave(doc:vs.TextDocument){
    return ws.getConfiguration('files',doc).get<string>('autoSave')??'unknown';
}

async function disk(path:string,expected:string){
    if(await realpath(path)!==path)throw Error('링크 또는 경로 별칭 차단');
    const f=await open(path,constants.O_NOFOLLOW|constants.O_NONBLOCK|constants.O_RDONLY);
    try{
        const info=await f.stat();
        if(!info.isFile()||info.nlink!==1||!(info.mode&0o222)||info.size>2*1024*1024)
            throw Error('읽기 전용 파일 또는 지원하지 않는 문서');
        const raw=await f.readFile();
        if(hash(raw)!==expected)throw Error('디스크 원문 변경 · 다시 검토하세요.');
        return raw;
    }finally{await f.close();}
}

export class PendingBuffer {
    private editor?:vs.TextEditor;
    private approved?:Row;
    private expires=0;
    constructor(private readonly proposal:Proposal,private readonly docs:Snapshot,
                private readonly doc:vs.TextDocument, private readonly reviewed:string,
                private readonly check:()=>void){}

    validate(){
        this.check();
        const original=bufferTarget(this.proposal,this.docs,autoSave(this.doc),!!this.reviewed);
        if(this.doc.isClosed||this.doc.isDirty||!win.state.focused || this.doc.uri.toString()!==original.uri ||
            this.doc.version!==original.version||hash(this.doc.getText())!==original.body||
            (this.editor && (win.activeTextEditor!==this.editor||this.editor.document!==this.doc)))
            throw Error('대상 문서 또는 창 상태가 변경되었습니다. 새 제안을 만드세요.');
        if(this.expires && performance.now()>=this.expires)throw Error('버퍼 승인 시간 만료');
        return documentInfo(original);
    }

    async focus(){
        this.validate();
        this.editor=await win.showTextDocument(this.doc,{preview:false});
        return this.validate();
    }

    async approve(event:Event,root:string){
        const info=this.validate();
        const b=event.binding,file=b.files[0];
        const target=this.proposal.files[0];
        if(b.kind!=='buffer'||b.proposal!==this.proposal.label||b.files.length!==1||
           file.path!==target.path||file.before!==target.before||hash(event.diff)!==b.displayHash||
           !b.document||Object.entries(info).some(([k,v])=>b.document[k]!==v))
            throw Error('승인과 문서 정보 불일치');
        this.expires=performance.now()+120000;
        const answer=await win.showWarningMessage('QAgent · 편집기 버퍼에만 적용',
            {modal:true,detail:[root,target.path+' · '+b.proposal+' · 문서 v'+info.version,
             '저장은 직접 합니다. 되돌릴 때 VS Code Undo를 사용하세요. 다른 확장이나 외부 프로그램의 저장까지 막을 수는 없습니다.',
             '원본 '+file.before,'변경 '+file.after,'검토한 Diff '+this.reviewed].join('\n\n')},
            '검토로 돌아가기','버퍼에 적용');
        if(answer!=='버퍼에 적용')return false;
        await disk(this.doc.uri.fsPath,file.before);
        this.validate();
        this.approved=file;
        return true;
    }

    async commit(result:Row){
        const file=this.approved;
        this.approved=undefined;
        if(!file||!this.editor||file.path!==result.path||file.before!==result.before||file.after!==result.after||
           hash(result.text)!==this.reviewed)throw Error('검토한 제안과 승인 결과가 일치하지 않습니다.');
        const raw=await disk(this.doc.uri.fsPath,file.before);
        const bom=raw.subarray(0,3).equals(Buffer.from([239,187,191]));
        const before=raw.subarray(bom?3:0).toString('utf8');
        const data=Buffer.from((bom?'\ufeff':'')+result.text,'utf8');
        if(hash(data)!==file.after||before!==this.doc.getText()||result.bom!==bom||
            before.endsWith('\n')!==result.text.endsWith('\n'))
            throw Error('인코딩, 마지막 개행 또는 변경안 불일치');
        // 이 시점부터 편집 요청 제출까지 await를 두지 않는다. TextEditor.edit는 한 문서 버전에 묶인다.
        const prior=this.validate();
        const range=new vs.Range(new vs.Position(0,0),this.doc.positionAt(before.length));
        const ok=await this.editor.edit(e=>e.replace(range,result.text),{undoStopBefore:true,undoStopAfter:true});
        if(!ok)throw Error('편집기가 변경을 거부했습니다. 다시 검토하세요.');
        try{
            await disk(this.doc.uri.fsPath,file.before);
            if(this.doc.isClosed||!this.doc.isDirty||this.doc.version<=prior.version||
               this.doc.getText()!==result.text||autoSave(this.doc)!=='off')throw Error();
        }catch{
            throw Error('편집 후 상태가 예상과 다릅니다. 자동 저장·외부 변경과 현재 버퍼를 확인하세요. 추가 편집 보호를 위해 자동 복원하지 않습니다.');
        }
        return '버퍼에 반영했습니다 · 미저장 · 디스크 원본 대조 완료. Ctrl+S로 저장하고 변경을 되돌릴 때는 VS Code Undo를 사용하세요.';
    }
}
