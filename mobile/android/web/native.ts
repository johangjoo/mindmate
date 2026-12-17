import { route } from './routes';
import { media } from './media';
import { createCapture, type CaptureReply } from './capture';

type Reply = { id: number; status: number; code?: string; userId?: string; userName?: string; text?: string; data?: string; headers?: Record<string,string> };
const waiting = new Map<number, (value: Reply) => void>();
let session = '';
let serial = 0;
let capturePort: MessagePort | undefined;
const capture = createCapture(packet=>{
  if(!capturePort || !session)throw new Error('로그인이 필요합니다.');
  capturePort.postMessage(packet);
});
Object.defineProperty(window, 'mindMateRecorder', {value: capture.controls});
let resolvePort: (p: MessagePort) => void;
const ready = new Promise<MessagePort>(resolve => { resolvePort=resolve; });
function receive(event: MessageEvent) {
  if(event.data !== 'mindmate:connect' || event.ports.length!==1) return;
  window.removeEventListener('message', receive);
  const port=event.ports[0];
  capturePort=port;
  port.onmessage=e=>{
    const answer: Reply | CaptureReply=JSON.parse(e.data);
    if('kind' in answer){capture.receive(answer);return;}
    waiting.get(answer.id)?.(answer);
  };
  resolvePort(port);
}
window.addEventListener('message',receive);

class Problem extends Error {
  constructor(readonly status: number, text?:string, readonly code?: string) {
    super(text || ({
      400:'입력한 내용을 확인해 주세요.',401:'사용자 ID와 API 키를 확인해 주세요.',403:'접근 권한이 없습니다.',
      404:'항목을 찾지 못했습니다.',409:'변경된 내용이 있습니다. 다시 조회해 주세요.',413:'파일이 너무 큽니다.',
      422:'입력 형식을 확인해 주세요.',429:'잠시 후 다시 시도해 주세요.',503:'서버에 연결할 수 없습니다.',
      504:'서버 응답 시간이 초과됐습니다. 변경 사항을 다시 확인해 주세요.'
    } as Record<number,string>)[status] || '요청을 처리하지 못했습니다.');
  }
}

async function send(packet:Record<string,unknown>,signal?:AbortSignal|null):Promise<Reply>{
  const id=++serial;
  let guard=0;
  const port=await Promise.race([ready,new Promise<never>((_,reject)=>{
    guard=window.setTimeout(()=>reject(new Problem(503,'앱을 닫고 다시 열어 주세요.')),8000);
  })]).finally(()=>window.clearTimeout(guard));
  if(signal?.aborted)throw new DOMException('cancel','AbortError');
  if(waiting.size>=32)throw new Problem(429);
  return new Promise((resolve,reject)=>{
    const end=()=>{waiting.delete(id);window.clearTimeout(timer);signal?.removeEventListener('abort',cancel);};
    const cancel=()=>{end();port.postMessage(JSON.stringify({kind:'cancel',id}));reject(new DOMException('cancel','AbortError'));};
    const timer=window.setTimeout(()=>{end();reject(new Problem(504));},String(packet.path).endsWith('/extract')?915000:140000);
    waiting.set(id,r=>{end();if(r.status>=200&&r.status<300)resolve(r);else reject(new Problem(r.status,undefined,r.code));});
    signal?.addEventListener('abort',cancel,{once:true});
    try { port.postMessage(JSON.stringify({...packet,id})); } catch(e) { end();reject(e); }
  });
}
function encode(content:ArrayBuffer){
  const v=new Uint8Array(content);
  if(v.length>10*1024*1024)throw new Problem(413);
  const chunks:string[]=[];
  for(let p=0;p<v.length;p+=16384)chunks.push(String.fromCharCode(...v.subarray(p,p+16384)));
  return btoa(chunks.join(''));
}
function decode(s:string) {
  const raw=atob(s), result=new Uint8Array(raw.length);
  for(let i=0;i<raw.length;i++)result[i]=raw.charCodeAt(i);
  return result;
}
const json=(value:unknown,status=200)=>new Response(JSON.stringify(value),{status,headers:{'Content-Type':'application/json'}});
const ok=(data:unknown)=>json({success:true,data});
const original=window.fetch.bind(window);

window.fetch=async(input,options={})=>{
  const url=new URL(input instanceof Request ? input.url : String(input),location.href);
  if(url.origin!==location.origin)throw new TypeError('다른 주소로 요청할 수 없습니다.');
  if(!url.pathname.startsWith('/api/v1/'))return original(input,options);
  const path=url.pathname.slice('/api/v1/'.length)+url.search;
  const method=(options.method||'GET').toUpperCase();
  const headers=new Headers(options.headers);
  const signal=options.signal;
  try{
    const body=typeof options.body==='string'?JSON.parse(options.body):options.body??undefined;
    if(!['GET','HEAD'].includes(method)&&headers.get('X-Mindmate-Request')!=='1')throw new Problem(403);
    if(path==='auth'&&method==='GET'){
      const r=await send({kind:'auth'},signal);
      session=r.userId||'';
      return ok({authenticated:!!session,defaultAvailable:false});
    }
    if(path==='auth/login'&&method==='POST'){
      const r=await send({kind:'login',userId:body.userId,apiKey:body.apiKey},signal);
      session=r.userId!;
      return ok({userId:session,userName:r.userName});
    }
    if(path==='auth/logout'&&method==='POST'){
      await send({kind:'logout'},signal);session='';return ok(null);
    }
    const userId=session;
    if(!userId)throw new Problem(401);
    const expected=headers.get('X-Mindmate-Account');
    if((expected !== null || /^instructions(?:\/|$)/.test(path)) && expected!==userId)throw new Problem(409);
    const call=Object.assign(async(suffix:string,method='GET',payload?:unknown,h?:Record<string,string>,binary=false)=>{
      if(session!==userId)throw new Problem(409);
      const upload=payload instanceof ArrayBuffer;
      const r=await send({kind:'request',userId,path:suffix,method,upload,binary,
        body:upload?encode(payload):JSON.stringify(payload),
        contentType:h?.['Content-Type'],idempotency:h?.['Idempotency-Key']},signal);
      if(session!==userId)throw new Problem(409);
      if(binary)return new Response(decode(r.data!),{headers:r.headers,status:r.status});
      return r.text?JSON.parse(r.text):null;
    },{userId});
    if(path==='profile'&&method==='GET'){
      const profile=await call('');
      if(profile.user_id!==userId)throw new Problem(409);
      return ok({userId,userName:profile.user_name,robotName:profile.robot_name??null});
    }
    const data=/^(avatars|voices)(\/|\?|$)/.test(path)
      ?await media(path,method,body,headers,call)
      :await route(path,method,body,call);
    return data instanceof Response?data:ok(data);
  }catch(err){
    if(signal?.aborted)throw err;
    const problem=err instanceof Problem?err:new Problem(400,err instanceof Error&&/^[가-힣]/.test(err.message)?err.message:undefined);
    return json({success:false,message:problem.message,code:problem.code},problem.status);
  }
};
