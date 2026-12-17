import io
import tempfile
import time
import unittest
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from server.avatar_api import create_router
from server.avatar_service import AvatarService, MAX_UPLOAD_BYTES


def fixture():
    image = Image.new('RGBA', (256, 256))
    ImageDraw.Draw(image).rectangle((80, 30, 180, 220), fill=(40, 100, 160, 255))
    output = io.BytesIO()
    image.save(output, 'PNG')
    return output.getvalue()


class Provider:
    def __init__(self):
        self.calls = 0

    async def generate(self, image, prompt, *, safety_identifier):
        self.calls += 1
        return fixture()


class AvatarApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.provider = Provider()
        self.service = AvatarService(self.tmp.name, self.provider)
        def auth(user_id: str, x_api_key: str = Header(default='')):
            if x_api_key != 'key-' + user_id:
                raise HTTPException(401)
        app = FastAPI()
        app.include_router(create_router(auth, service=self.service))
        self.client = TestClient(app)
        self.client.__enter__()
        self.base = '/users/alice/avatars'
        self.headers = {'X-API-Key': 'key-alice'}

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.tmp.cleanup()

    def upload(self, key=None):
        response = self.client.post(self.base, params={'name': '새 캐릭터'},
            headers=dict(self.headers, **{'Idempotency-Key': key or str(uuid4())}), content=fixture())
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()['avatar']

    def ready(self):
        record = self.upload()
        for _ in range(200):
            record = self.client.get(self.base+'/'+record['avatar_id'], headers=self.headers).json()['avatar']
            if record['status'] in ('ready', 'error'):
                self.assertEqual(record['status'], 'ready')
                return record
            time.sleep(.01)
        self.fail('mock generation timeout')

    def test_auth_required_for_every_operation_and_asset_owner(self):
        for method, path, kwargs in [('get', '', {}), ('get', '/current', {}),
                ('post', '', {'content': fixture()}), ('put', '/selection', {'json': {}}),
                ('get', '/'+'a'*32, {}), ('delete', '/'+'a'*32, {}),
                ('get', '/'+'a'*32+'/assets/idle.png', {})]:
            self.assertEqual(getattr(self.client, method)(self.base+path, **kwargs).status_code, 401)
        self.assertEqual(self.provider.calls, 0)
        ready = self.ready()
        url = ready['frames']['idle']['url']
        self.assertEqual(self.client.get(url, headers=self.headers).status_code, 200)
        bob_url = url.replace('/alice/', '/bob/')
        self.assertEqual(self.client.get(bob_url, headers={'X-API-Key': 'key-bob'}).status_code, 404)
        self.assertEqual(self.client.get(bob_url, headers=self.headers).status_code, 401)

    def test_list_select_current_asset_and_delete_contract(self):
        listing = self.client.get(self.base, headers=self.headers).json()
        self.assertEqual(listing, dict(avatars=[], selection=None, selection_version=0,
                                     limits=dict(max_bytes=MAX_UPLOAD_BYTES, max_avatars=5)))
        ready = self.ready()
        self.assertEqual(set(ready['frames']), {'idle', 'talk_1', 'talk_2'})
        selected = self.client.put(self.base+'/selection', headers=self.headers,
            json=dict(avatar_id=ready['avatar_id'], selection_version=0))
        self.assertEqual(selected.status_code, 200)
        current = self.client.get(self.base+'/current', headers=self.headers)
        self.assertEqual(current.json(), dict(selection_version=1, avatar=ready))
        self.assertIn('no-store', current.headers['cache-control'])
        image = self.client.get(ready['frames']['idle']['url'], headers=self.headers)
        self.assertEqual(image.headers['content-type'], 'image/png')
        self.assertEqual(Image.open(io.BytesIO(image.content)).size, (768, 768))
        self.assertEqual(self.client.put(self.base+'/selection', headers=self.headers,
            json=dict(avatar_id=None, selection_version=0)).status_code, 409)
        deleted = self.client.delete(self.base+'/'+ready['avatar_id'], headers=self.headers)
        self.assertEqual(deleted.json(), dict(deleted=True, selection=None, selection_version=2))
        self.assertEqual(self.client.get(ready['frames']['idle']['url'], headers=self.headers).status_code, 404)

    def test_invalid_requests_cannot_generate_or_mutate(self):
        for content in (b'<svg/>', b'GIF89a'):
            response = self.client.post(self.base, params={'name':'sample'}, headers=dict(self.headers,
                **{'Idempotency-Key': str(uuid4())}), content=content)
            self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.post(self.base, headers=self.headers, params={'name':'sample'}, content=fixture()).status_code, 422)
        too_big = self.client.post(self.base, headers=dict(self.headers,
            **{'Content-Length': str(MAX_UPLOAD_BYTES+1)}), content=b'')
        self.assertEqual(too_big.status_code, 413)
        for data in ({'avatar_id':None, 'selection_version':True}, {'avatar_id':None}, [],
                     {'avatar_id':None, 'selection_version':-1}):
            self.assertEqual(self.client.put(self.base+'/selection', headers=self.headers, json=data).status_code, 422)
        duplicate = b'{"avatar_id":null,"selection_version":0,"selection_version":0}'
        self.assertEqual(self.client.put(self.base+'/selection', headers=self.headers, content=duplicate).status_code, 422)
        self.assertEqual(self.provider.calls, 0)
        self.assertEqual(self.service.current('alice')['selection_version'], 0)

    def test_repeated_post_returns_same_avatar(self):
        key = str(uuid4())
        first, second = self.upload(key), self.upload(key)
        self.assertEqual(first['avatar_id'], second['avatar_id'])
        self.assertEqual(len(self.service.list('alice')['avatars']), 1)


if __name__ == '__main__':
    unittest.main()
