import { test } from 'node:test';
import assert from 'node:assert/strict';
import type { AddressInfo } from 'node:net';
import { createApi } from '../api/index';

test('exhibition requests use the verified cookie account and explicit confirmation', async () => {
  let forwarded = 0, uid='', forwardedBody:any;
  const app=createApi({secret:'fixture'.repeat(8),baseUrl:'http://fixture.invalid',secureCookie:false,
    fetch:async (input,opts) => {
      const path=new URL(String(input)).pathname;
      if(path==='/openapi.json') return Response.json({paths:{'/users/{user_id}/exhibition/reminders':{get:{},post:{}}}});
      if(path==='/users/demo') return Response.json({user_id:'demo',user_name:'fixture'});
      if (path.endsWith('/exhibition/reminders')) {
        forwarded++;uid=path;
        assert.equal(new Headers(opts?.headers).get('X-API-Key'),'fake-demo');
        if (opts?.body) forwardedBody=JSON.parse(String(opts.body));
        return Response.json({enabled:true});
      }
      return Response.json({}, {status:404});
    }});
  const server=app.listen(0,'127.0.0.1');
  await new Promise<void>(resolve=>server.once('listening',resolve));
  const base='http://127.0.0.1:'+(server.address() as AddressInfo).port+'/api/v1/';
  const call=(path:string,method='GET',body?:unknown,cookie?:string)=>fetch(base+path,{method,
    headers:{'X-Mindmate-Request':'1','Content-Type':'application/json',...(cookie?{Cookie:cookie}:{})},
    body:body===undefined?undefined:JSON.stringify(body)});
  try {
    const login=await call('auth/login','POST',{userId:'demo',apiKey:'fake-demo'});
    const cookie=login.headers.get('set-cookie')!.split(';')[0];
    const body={action:'prepare',title:'체험 일정',confirm:true,version:'a'.repeat(64)};
    assert.equal((await call('exhibition/reminders','POST',body)).status,401);
    for (const malformed of [{...body,confirm:'true'},{...body,version:'a'},{...body,title:' '}]) {
      assert.equal((await call('exhibition/reminders','POST',malformed,cookie)).status,400);
    }
    assert.equal(forwarded,0);
    assert.equal((await call('exhibition/reminders','POST',{...body,userId:'personal',apiKey:'fake-other'},cookie)).status,200);
    assert.equal(uid,'/users/demo/exhibition/reminders');
    assert.deepEqual(forwardedBody,body);
    assert.equal((await call('exhibition/reminders?userId=personal','GET',undefined,cookie)).status,200);
    assert.equal(uid,'/users/demo/exhibition/reminders');
  } finally {
    await new Promise<void>((resolve,reject)=>server.close(err=>err?reject(err):resolve()));
  }
});
