"""Bounded HTTP clients. No user key is ever sent to the VLM endpoint."""
import asyncio
import json
import math
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.parse import quote


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def request(url, headers, method='GET', body=None, timeout=10):
    encoded = None if body is None else json.dumps(body).encode()
    req = Request(url,data=encoded,method=method,headers={**headers,
        'Content-Type':'application/json','User-Agent':'MindMateProactive/1.0'})
    with build_opener(NoRedirect()).open(req,timeout=timeout) as response:
        data = response.read(2*1024*1024+1)
    if len(data) > 2*1024*1024:
        raise ValueError('response too large')
    return json.loads(data)


class CompanionClient:
    def __init__(self, url, user_id, key, device_id, *, device_name='MindMate'):
        self.url = url.rstrip('/')+'/users/'+quote(user_id,safe='')
        self.headers = {'X-API-Key':key}
        self.device_id = device_id
        self.device_name = device_name

    async def call(self,path,method='GET',body=None):
        return await asyncio.to_thread(request,self.url+path,self.headers,method,body)

    async def snapshot(self, *, include_followups=True):
        suffix = '?include_followups=true' if include_followups else ''
        return await self.call('/proactive-snapshot'+suffix)

    async def heartbeat(self,version):
        return await self.call('/device/heartbeat','POST',dict(device_id=self.device_id,name=self.device_name,applied_settings_version=version))

    async def claim(self,task,version):
        return await self.call('/reminder-claims','POST',dict(device_id=self.device_id,task_id=task['task_id'],
                              version=task['version'],kind=task.get('kind','reminder'),settings_version=version))

    async def outcome(self,delivery_id,status,reason=None):
        return await self.call('/reminder-deliveries/'+quote(delivery_id,safe=''),'POST',
            dict(device_id=self.device_id,status=status,reason=reason))


class VLMClient:
    def __init__(self,url,token='', *, api_key=''):
        self.url = url.rstrip('/')+'/v1/intent'
        if api_key and not url.startswith('https://'):
            raise ValueError('Public inference requires HTTPS')
        self.headers = {'X-API-Key':api_key} if api_key else {'Authorization':'Bearer '+token}

    async def infer(self,frames):
        from uuid import uuid4
        from proactive.ysi_intent import parse_intent
        rid = uuid4().hex
        result = await asyncio.to_thread(request,self.url,self.headers,'POST',dict(request_id=rid,
            frames=[{'timestamp':f['timestamp'],'jpeg':f['jpeg']} for f in frames]),90)
        if not isinstance(result, dict) or result.get('request_id') != rid or result.get('observed_at') != frames[-1]['timestamp'] or result.get('policy') != 'focus_aware':
            raise ValueError('VLM response mismatch')
        if not isinstance(result.get('prediction'), dict):
            raise ValueError('invalid VLM prediction')
        prediction = dict(result['prediction'])
        count = prediction.pop('person_count', None)
        parsed = parse_intent(json.dumps(prediction))
        if parsed.error or parsed.attention is None or type(count) is not int or not 0 <= count <= 100:
            raise ValueError('invalid VLM prediction')
        latency = result.get('latency_s')
        if type(latency) not in (int, float) or not math.isfinite(latency) or latency < 0:
            raise ValueError('invalid VLM latency')
        return dict(parsed.prediction(),person_count=count,
                    allowed=count==1 and parsed.attention=='CASUAL' and parsed.decision=='ASK_PERMISSION',
                    observed_at=result['observed_at'],latency_s=latency)
