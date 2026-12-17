export type CaptureReply = {kind:'capture'; id:number; state:'recording'|'finished'; error:string; data:string};
const errors:Record<string,string> = {
  denied:'설정 → 애플리케이션 → MindMate → 권한에서 마이크를 허용하세요.',
  busy:'마이크를 사용하는 다른 앱을 닫고 다시 시도하세요.',
  interrupted:'녹음이 중단됐습니다. 앱을 화면에 띄운 채 다시 녹음하세요.',
  unsupported:'이 기기에서 녹음을 시작할 수 없습니다. 녹음 파일을 선택하세요.',
  short:'3초 이상 녹음하세요.',
  empty:'녹음된 소리가 없습니다. 빠른 설정에서 마이크 사용을 확인하세요.',
  failed:'녹음을 완료하지 못했습니다. 다시 시도하거나 음성 파일을 선택하세요.',
};
type Pending = {id:number; started:()=>void; finish:(error:string,data?:string)=>void; cancel:()=>void};
export function createCapture(post:(packet:string)=>void) {
  let serial=0;
  let active:Pending|undefined;
  const send=(id:number, action:string)=>post('capture:'+JSON.stringify({action,id}));
  const controls = {
    start(signal:AbortSignal, onStarted:()=>void):Promise<Blob>{
      return new Promise((resolve,reject)=>{
        if(active){reject(new Error(errors.busy));return;}
        if(signal.aborted){reject(new DOMException('cancel','AbortError'));return;}
        const id=++serial;
        let timer:ReturnType<typeof setTimeout>, recording=false;
        const finish=(error:string,data='')=>{
          if(active?.id!==id)return;
          active=undefined;
          clearTimeout(timer);
          signal.removeEventListener('abort', cancel);
          if(error){reject(new Error(errors[error]||errors.failed));return;}
          try {
            if(!data || data.length>4*1024*1024)throw new Error();
            const binary=atob(data);
            if(binary.length<=44 || !binary.startsWith('RIFF') || binary.slice(8,12)!=='WAVE')throw new Error();
            const bytes=new Uint8Array(binary.length);
            for(let i=0;i<binary.length;i++)bytes[i]=binary.charCodeAt(i);
            resolve(new Blob([bytes],{type:'audio/wav'}));
          } catch {reject(new Error(errors.failed));}
        };
        const cancel=()=>{
          if(active?.id!==id)return;
          try {send(id,'cancel');} catch { /* document closing */ }
          finish('interrupted');
        };
        active={id,finish,cancel,started:()=>{
          if(recording)return;
          recording=true;
          clearTimeout(timer);
          timer=setTimeout(cancel,40000);
          onStarted();
        }};
        signal.addEventListener('abort',cancel,{once:true});
        timer=setTimeout(cancel,90000);
        try {send(id,'start');} catch {finish('failed');}
      });
    },
    stop(){
      if(active)try {send(active.id,'stop');} catch {active.cancel();}
    },
  };
  return {controls, receive(message:CaptureReply){
    if(!active || active.id!==message.id)return;
    if(message.state==='recording')active.started();
    else if(message.state==='finished')active.finish(message.error,message.data);
  }};
}
