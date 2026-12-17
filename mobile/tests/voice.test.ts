import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { AddressInfo } from 'node:net';
import { createApi } from '../api/index';

test('voice uploads preserve binary bytes and authenticated owner, and reject invalid or unconfirmed writes', async () => {
  const id = 'a'.repeat(32);
  const sent: { path: string; method: string; body?: BodyInit | null; key: string | null; type: string | null }[] = [];
  const transport: typeof fetch = async (input, init) => {
    const url = new URL(String(input)), headers = new Headers(init?.headers);
    if (url.pathname === '/openapi.json') return Response.json({paths:{
      '/users/{user_id}/voices':{get:{},post:{}},
      '/users/{user_id}/voices/{voice_id}':{patch:{},delete:{}},
      '/users/{user_id}/voices/selection':{put:{}}, '/users/{user_id}/voices/preferences':{get:{},put:{}}
    }});
    if (url.pathname === '/users/fixture') return Response.json({user_id:'fixture',user_name:'Fixture'});
    sent.push({path:url.pathname+url.search,method:init?.method||'GET',body:init?.body,key:headers.get('X-API-Key'),type:headers.get('Content-Type')});
    if (url.pathname.endsWith('/preferences') && init?.method === 'PUT' && JSON.parse(String(init.body)).expected_version === 9)
      return Response.json({detail:'stale'}, {status:409});
    return Response.json({voice_id:id});
  };
  const app = createApi({baseUrl:'https://test.invalid',secret:'z'.repeat(32),secureCookie:false,fetch:transport});
  const server = app.listen(0,'127.0.0.1');
  await new Promise<void>(resolve => server.once('listening',resolve));
  try {
    const base = 'http://127.0.0.1:'+(server.address() as AddressInfo).port+'/api/v1/';
    const headers = {'X-Mindmate-Request':'1','Content-Type':'application/json'};
    const login = await fetch(base+'auth/login',{method:'POST',headers,body:JSON.stringify({userId:'fixture',apiKey:'fixture-key'})});
    const cookie=login.headers.get('set-cookie')!.split(';')[0], authorized={...headers,Cookie:cookie};
    const bytes = Buffer.from([0,255,10,13,240,128]);
    const audioHeaders = {...authorized,'Content-Type':'application/octet-stream'};
    const upload = await fetch(base+'voices?name='+encodeURIComponent('시험 목소리')+'&user_id=other',{method:'POST',headers:audioHeaders,body:bytes});
    assert.equal(upload.status,202);
    assert.deepEqual(Buffer.from(sent.at(-1)!.body as Uint8Array),bytes);
    assert.equal(sent.at(-1)!.path,'/users/fixture/voices?name='+encodeURIComponent('시험 목소리'));
    assert.equal(sent.at(-1)!.key,'fixture-key'); assert.equal(sent.at(-1)!.type,'application/octet-stream');
    const before=sent.length;
    assert.equal((await fetch(base+'voices?name=x',{method:'POST',headers:{'Content-Type':'application/octet-stream','X-Mindmate-Request':'1'},body:bytes})).status,401);
    assert.equal((await fetch(base+'voices?name=x',{method:'POST',headers:{...audioHeaders,Origin:'https://other.invalid'},body:bytes})).status,403);
    assert.equal((await fetch(base+'voices?name=x',{method:'POST',headers:audioHeaders,body:Buffer.alloc(10*1024*1024+1)})).status,413);
    assert.equal((await fetch(base+'voices/'+id,{method:'DELETE',headers:authorized,body:JSON.stringify({confirm:false})})).status,400);
    assert.equal((await fetch(base+'voices/selection',{method:'PUT',headers:authorized,body:JSON.stringify({voice_id:id,revision:1,tts_model:'qwen-1.7b'})})).status,410);
    const put=(body:unknown, h:HeadersInit=authorized)=>fetch(base+'voices/preferences',{method:'PUT',headers:h,body:JSON.stringify(body)});
    const realtime = {mode:'realtime',voice:'marin'};
    const custom = {mode:'custom',voice_id:id,revision:2,tts_model:'qwen-1.7b'};
    assert.equal((await put({preference:realtime})).status,400);
    assert.equal((await put({expected_version:0})).status,400);
    assert.equal((await put({expected_version:-1,preference:custom})).status,400);
    assert.equal((await put({expected_version:0,preference:{...custom,revision:0}})).status,400);
    assert.equal((await put({expected_version:0,preference:realtime},headers)).status,401);
    assert.equal(sent.length,before);
    assert.equal((await fetch(base+'voices/preferences?user_id=other',{headers:authorized})).status,200);
    assert.equal(sent.at(-1)?.path,'/users/fixture/voices/preferences');
    for (const preference of [realtime, custom]) {
      assert.equal((await put({expected_version:1,preference:{...preference,user_id:'other'},user_id:'other'})).status,200);
      assert.equal(sent.at(-1)?.path,'/users/fixture/voices/preferences');
      assert.equal(sent.at(-1)?.key,'fixture-key');
      assert.deepEqual(JSON.parse(String(sent.at(-1)?.body)),{expected_version:1,preference});
    }
    assert.equal((await put({expected_version:9,preference:realtime})).status,409);
    assert.equal((await put({expected_version:2,preference:null})).status,200);
    assert.deepEqual(JSON.parse(String(sent.at(-1)?.body)),{expected_version:2,preference:null});
    assert.equal((await fetch(base+'voices/'+id,{method:'PATCH',headers:authorized,body:JSON.stringify({transcript:'확인',user_id:'other'})})).status,200);
    assert.deepEqual(JSON.parse(String(sent.at(-1)!.body)),{transcript:'확인'});
    assert.equal(sent.at(-1)!.path,'/users/fixture/voices/'+id+'?require_unselected=true');
    assert.equal((await fetch(base+'voices/'+id,{method:'DELETE',headers:authorized,body:JSON.stringify({confirm:true})})).status,200);
    assert.equal(sent.at(-1)!.method,'DELETE');
    assert.equal(sent.at(-1)!.path,'/users/fixture/voices/'+id+'?require_unselected=true');
    assert.equal(sent.at(-1)!.body,undefined);
  } finally {
    server.closeAllConnections();
    await new Promise<void>(resolve => server.close(()=>resolve()));
  }
});
