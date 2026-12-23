import type {SecretStorage} from 'vscode';
import {createHash} from 'node:crypto';
import type {Row} from './winHost';

export const sha=(text:string)=>createHash('sha256').update(text,'utf8').digest('hex');
const encoded=(body:string,bom:boolean)=>sha((bom?'\ufeff':'')+body);
const failed='복원본을 확인할 수 없습니다. 저장소와 파일 경로를 확인하세요.';

type Saved={version:1,key:string,before:string,after:string,original:string,bom:boolean,at:number};

// SecretStorage is local to this VS Code profile. Bind each record to one full
// workspace and file, including the actual UTF-8 BOM and line endings.
export function recoveryKey(folder:string,rel:string){
    return 'winRestore.v1.'+sha(JSON.stringify([folder.toLowerCase(),rel.toLowerCase()]));
}
export function newCopy(key:string,disk:Row,original:string,after:string):Saved{
    if(disk.body!==original||typeof disk.bom!=='boolean'||disk.raw!==encoded(original,disk.bom)||
       original===after||Buffer.byteLength(after,'utf8')+(disk.bom?3:0)>250000)throw Error(failed);
    return {version:1,key,before:disk.raw,after:encoded(after,disk.bom),original,bom:disk.bom,at:Date.now()};
}
export async function readCopy(secrets:SecretStorage,key:string):Promise<Saved|undefined>{
    let record:Saved;
    try{
        const raw=await secrets.get(key);
        if(raw===undefined)return;
        record=JSON.parse(raw);
    }catch{throw Error(failed);}
    if(!record||record.version!==1||record.key!==key||typeof record.bom!=='boolean'||
       typeof record.original!=='string'||Buffer.byteLength(record.original)>250000||
       !Number.isSafeInteger(record.at)||!/^[a-f0-9]{64}$/.test(record.after)||
       record.before===record.after||record.before!==encoded(record.original,record.bom))
        throw Error(failed);
    return record;
}
export async function storeCopy(secrets:SecretStorage,copy:Saved,valid:()=>void){
    const prior=await readCopy(secrets,copy.key);
    if(prior){
        if(prior.before===copy.before&&prior.after===copy.after)return;
        throw Error('이 파일의 다른 복원본이 있습니다. 기존 복원본을 확인하고 필요하면 먼저 삭제하세요.');
    }
    valid();
    const raw=JSON.stringify(copy);
    try{
        await secrets.store(copy.key,raw);
        if(await secrets.get(copy.key)!==raw)throw Error();
    }catch{throw Error('VS Code에 복원본을 보관할 수 없어 적용을 중단했습니다.');}
}
export function matchSaved(copy:Saved,disk:Row,body:string){
    if(disk.body!==body||copy.bom!==disk.bom||disk.raw!==copy.after||encoded(body,copy.bom)!==copy.after)
        throw Error('저장한 변경안과 현재 파일이 다릅니다. 추가 편집, 인코딩과 줄바꿈을 확인하세요.');
}
