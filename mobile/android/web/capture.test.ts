import test from 'node:test';
import assert from 'node:assert/strict';
import { createCapture } from './capture';

function fixture(){
  const messages:Array<{action:string;id:number}>=[];
  const channel=createCapture(packet=>{
    assert.ok(packet.startsWith('capture:'));
    messages.push(JSON.parse(packet.slice(8)));
  });
  const controller=new AbortController();
  let started=0;
  const begin=()=>channel.controls.start(controller.signal,()=>{started++});
  const finish=(id:number,error:string,data='')=>channel.receive({kind:'capture',id,state:'finished',error,data});
  const recording=(id:number)=>channel.receive({kind:'capture',id,state:'recording',error:'',data:''});
  return {channel,controller,begin,finish,recording,messages,started:()=>started};
}
test('capture waits for actual recording, ignores stale events, and returns audio/wav only on finish',async()=>{
  const f=fixture(), result=f.begin();
  assert.equal(f.started(),0);
  f.recording(2); assert.equal(f.started(),0);
  f.recording(1); f.recording(1); assert.equal(f.started(),1);
  f.channel.controls.stop();
  const bytes=Buffer.alloc(96044);
  bytes.write('RIFF'); bytes.write('WAVE',8);
  f.finish(1,'',bytes.toString('base64'));
  const blob=await result;
  assert.equal(blob.type,'audio/wav');
  assert.deepEqual(Buffer.from(await blob.arrayBuffer()),bytes);
  assert.deepEqual(f.messages,[{action:'start',id:1},{action:'stop',id:1}]);
});
test('dismissal aborts the outstanding native request without losing the next one',async()=>{
  const f=fixture(), first=f.begin();
  await assert.rejects(f.begin(),/다른 앱/);
  f.controller.abort();
  await assert.rejects(first,/중단/);
  assert.deepEqual(f.messages.at(-1),{action:'cancel',id:1});
  const next=f.channel.controls.start(new AbortController().signal,()=>{});
  f.finish(1,'denied'); f.finish(2,'short');
  await assert.rejects(next,/3초/);
});
test('permission, silent input, busy hardware and corrupt data get separate messages',async()=>{
  const f=fixture();
  for(const [code,reason] of [['denied',/권한/],['empty',/소리/],['busy',/다른 앱/],['',/완료하지/]] as const){
    const result=f.begin();
    f.finish(f.messages.at(-1)!.id,code,'not WAV');
    await assert.rejects(result,reason);
  }
});
