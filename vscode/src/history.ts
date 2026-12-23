import * as vs from 'vscode';
import {Row,id} from './core';

export type Chat={key:string,name:string,messages:Row[]};
export const blank=():Chat=>({key:id(),name:'새 대화',messages:[]});

// 재열기는 표시용 원문만 복원한다. 링크, 제안, 실행 결과, 권한은 보존하지 않는다.
export function archive(chats:Chat[]) {
    return chats.slice(-20).map(c=>({key:c.key,name:c.name.slice(0,80),messages:
        c.messages.filter(m=>!m.volatile&&(m.role==='user'||m.role==='agent')).filter(m=>m.text)
          .slice(-60).map(m=>({role:m.role,text:String(m.text).slice(0,16000),...(m.origin?{origin:m.origin}:{})}))}));
}
export class History {
    chats:Chat[]=[];
    current=blank();
    private queue=Promise.resolve();
    constructor(private uri:vs.Uri|undefined,private enabled:()=>boolean){}
    async load(){
        if(this.uri && this.enabled()){
            try{
                const data=await vs.workspace.fs.readFile(this.uri);
                const saved=JSON.parse(Buffer.from(data).toString('utf8'));
                this.chats=archive(saved);
            }catch(e){
                if(!(e instanceof vs.FileSystemError && e.code==='FileNotFound'))
                    throw Error('저장된 대화 읽기 실패 · 저장 경로와 파일을 확인하세요.');
            }
        }
        this.create();
    }
    create(){
        this.current=blank();
        this.chats=this.chats.filter(c=>c.messages.length).slice(-19);
        this.chats.push(this.current);
    }
    save(){
        const uri=this.uri;
        if(!uri||!this.enabled())return;
        const data=Buffer.from(JSON.stringify(archive(this.chats)));
        this.queue=this.queue.then(async()=>{
            if(!this.enabled())return;
            await vs.workspace.fs.createDirectory(vs.Uri.joinPath(uri,'..'));
            await vs.workspace.fs.writeFile(uri,data);
        }).catch(()=>{void vs.window.showErrorMessage('QAgent 로컬 대화 저장 실패');});
    }
    async pick(){
        const item=await vs.window.showQuickPick(this.chats.filter(c=>c.messages.length).reverse().map(chat=>({
            label:chat.name,description:chat===this.current?'현재 대화':'',chat})),{title:'프로젝트 대화 이력'});
        if(!item)return;
        const action=await vs.window.showQuickPick(['열기','이름 변경','삭제'],{title:item.label});
        if(!action)return;
        if(action==='이름 변경'){
            const name=await vs.window.showInputBox({title:'대화 이름',value:item.label});
            if(name?.trim())item.chat.name=name.trim().slice(0,80);
        }else if(action==='삭제'){
            if(await vs.window.showWarningMessage('이 대화를 삭제할까요?',{modal:true},'삭제')!=='삭제')return;
            this.chats=this.chats.filter(c=>c!==item.chat);
            if(item.chat===this.current)this.create();
            else {this.save();return;}
        }else{
            this.current=item.chat;
        }
        this.save();
        return action!=='이름 변경';
    }
}
