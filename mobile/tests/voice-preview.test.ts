import assert from 'node:assert/strict';
import { test } from 'node:test';
import type { AddressInfo } from 'node:net';
import { createApi } from '../api/index';

test('personal preview prepares one private clip and serves authenticated media ranges', async () => {
  const voice = 'a'.repeat(32);
  const handle = 'd'.repeat(48);
  const wav = Buffer.alloc(48);
  wav.write('RIFF'); wav.writeUInt32LE(wav.length - 8, 4); wav.write('WAVEfmt ', 8);
  wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22); wav.writeUInt32LE(24000, 24);
  wav.writeUInt32LE(48000, 28); wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34);
  wav.write('data', 36); wav.writeUInt32LE(4, 40);
  let syntheses = 0, binding = '', malformed = false;
  const transport: typeof fetch = async (input, init) => {
    const url = new URL(String(input)), headers = new Headers(init?.headers);
    if (url.pathname === '/openapi.json') return Response.json({ paths: {
      '/users/{user_id}/inference/tts/voices/{voice_id}/preview':{post:{}},
      '/users/{user_id}/inference/tts/voices/previews/{handle}':{get:{}}
    } });
    if (url.pathname === '/users/a') return Response.json({user_id:'a',user_name:'A'});
    assert.equal(headers.get('X-API-Key'), 'fixture');
    const session = headers.get('X-Mindmate-Preview-Session')!;
    assert.match(session, /^[a-f0-9]{64}$/);
    if (url.pathname.endsWith('/preview')) {
      assert.equal(url.pathname, '/users/a/inference/tts/voices/'+voice+'/preview');
      assert.equal(init?.method, 'POST'); assert.equal(init?.body, undefined);
      if (url.search !== '?revision=2') return Response.json({}, {status:409});
      syntheses++; binding = session;
      return Response.json({handle,expires_at:Date.now()+120000});
    }
    assert.equal(url.pathname,'/users/a/inference/tts/voices/previews/'+handle);
    assert.equal(init?.method,'GET');
    if (session !== binding) return Response.json({}, {status:404});
    return new Response(new Uint8Array(wav), {headers:{'Content-Type':'audio/wav','X-Voice-ID':voice,
      'X-Voice-Revision':'2','X-TTS-Model':malformed ? 'unexpected' : 'qwen-1.7b'}});
  };
  const app = createApi({baseUrl:'https://test.invalid', secret:'s'.repeat(64), secureCookie:false, fetch:transport});
  const server = app.listen(0,'127.0.0.1');
  await new Promise<void>(resolve=>server.once('listening',resolve));
  try {
    const base = 'http://127.0.0.1:'+(server.address() as AddressInfo).port;
    const headers = {'Content-Type':'application/json','X-Mindmate-Request':'1'};
    async function login() {
      const response = await fetch(base+'/api/v1/auth/login',{method:'POST',headers,body:JSON.stringify({userId:'a',apiKey:'fixture'})});
      return {...headers,Cookie:response.headers.get('set-cookie')!.split(';')[0]};
    }
    const auth = await login();
    const prepare = (query:string, h:HeadersInit=auth, body?:string)=>fetch(base+'/api/v1/voices/'+voice+'/preview?'+query,
      {method:'POST',headers:h,body});
    assert.equal((await prepare('revision=2',headers)).status,401);
    assert.equal((await prepare('revision=2',{...auth,Origin:'https://other.invalid'})).status,403);
    assert.equal((await prepare('revision=0')).status,400);
    assert.equal((await prepare('revision=2&user_id=b')).status,400);
    assert.equal((await prepare('revision=2',auth,JSON.stringify({text:'other'}))).status,400);
    assert.equal((await prepare('revision=1')).status,409);
    assert.equal(syntheses,0);
    const ready = await prepare('revision=2');
    assert.equal(ready.status,200);
    const {data} = await ready.json();
    assert.equal(data.url,'/api/v1/voices/previews/'+handle);
    const url = base + data.url;
    assert.equal((await fetch(url)).status,401);
    assert.equal((await fetch(url,{headers:await login()})).status,404);
    const head = await fetch(url,{method:'HEAD',headers:auth});
    assert.equal(head.headers.get('content-length'),String(wav.length));
    assert.equal((await head.arrayBuffer()).byteLength,0);
    const part = await fetch(url,{headers:{...auth,Range:'bytes=0-1'}});
    assert.equal(part.status,206); assert.equal(part.headers.get('content-range'),'bytes 0-1/48');
    assert.deepEqual(Buffer.from(await part.arrayBuffer()),wav.subarray(0,2));
    const full = await fetch(url,{headers:auth});
    assert.equal(full.headers.get('content-type'),'audio/wav');
    assert.equal(full.headers.get('cache-control'),'private, no-store');
    assert.deepEqual(Buffer.from(await full.arrayBuffer()),wav);
    assert.equal((await fetch(url,{headers:{...auth,Range:'bytes=900-'}})).status,416);
    malformed=true;
    assert.equal((await fetch(url,{headers:auth})).status,502);
    assert.equal(syntheses,1);
  } finally {
    server.closeAllConnections();
    await new Promise<void>(resolve=>server.close(()=>resolve()));
  }
});
