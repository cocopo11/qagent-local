import {createHash} from 'node:crypto';

// 승인된 공급자가 추후 전달하는 스트림용. 임시 저장소만 쓰며 성공 후 공개는 호출자의 책임이다.
type Sink={write:(bytes:Uint8Array)=>Promise<void>,discard:()=>Promise<void>};
export async function receiveVerified(source:AsyncIterable<Uint8Array>,pending:Sink,
    meta:{size:number,sha256:string},progress:(received:number,total:number)=>void,signal:AbortSignal){
    const digest=createHash('sha256');
    let received=0;
    try{
        if(!Number.isSafeInteger(meta.size)||meta.size<1||!/^[0-9a-f]{64}$/.test(meta.sha256))
            throw Error('배포 목록의 크기와 SHA-256을 확인하세요.');
        const check=()=>{if(signal.aborted)throw Error('취소됨 · 다시 시작하세요.');};
        check();progress(0,meta.size);
        for await(const bytes of source){
            check();
            if(received+bytes.byteLength>meta.size)throw Error('등록된 크기를 초과했습니다.');
            digest.update(bytes);
            await pending.write(bytes);
            received+=bytes.byteLength;progress(received,meta.size);
        }
        check();
        if(received!==meta.size)throw Error('전송이 중단됐습니다. 저장 공간과 연결을 확인하세요.');
        if(digest.digest('hex')!==meta.sha256)throw Error('무결성 불일치 · 원본 배포처를 확인하세요.');
        return received;
    }catch(err){
        await pending.discard();
        throw err;
    }
}
