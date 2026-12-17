"""Exercise the real server router and Pi sync together without a provider or DB."""
import asyncio
import io
from pathlib import Path
import sys
import tempfile
import unittest
from uuid import uuid4

import httpx
from fastapi import FastAPI, Header, HTTPException
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from avatar_client import AvatarSync
from ui_bridge import KioskBridge
from server.avatar_api import create_router
from server.avatar_service import AvatarService


class FakeImages:
    def __init__(self):
        self.calls = 0

    async def generate(self, source, prompt, *, safety_identifier):
        self.calls += 1
        image = Image.new('RGBA', (768, 768))
        ImageDraw.Draw(image).ellipse((160, 100, 600, 680), fill=(0, 120 + self.calls, 90, 255))
        out = io.BytesIO()
        image.save(out, format='PNG')
        return out.getvalue()


class AvatarPipelineTest(unittest.IsolatedAsyncioTestCase):
    async def test_upload_select_sync_offline_and_clear(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            provider = FakeImages()
            service = AvatarService(root=root / 'server', provider=provider)

            async def auth(user_id: str, x_api_key: str = Header(default='')):
                if user_id != 'same-account' or x_api_key != 'test-private-key':
                    raise HTTPException(401)

            app = FastAPI()
            app.include_router(create_router(auth, service=service))
            client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test')
            bridge = KioskBridge()
            sync = AvatarSync('http://test', 'same-account', 'test-private-key', bridge,
                              client=client, cache_root=root / 'pi')
            try:
                source = io.BytesIO()
                Image.new('RGB', (24, 24), (0, 150, 120)).save(source, format='PNG')
                headers = {'X-API-Key': 'test-private-key', 'Idempotency-Key': str(uuid4()), 'Content-Type': 'image/png'}
                prefix = '/users/same-account/avatars'
                upload = await client.post(prefix + '?name=Test', content=source.getvalue(), headers=headers)
                self.assertEqual(upload.status_code, 202)
                avatar_id = upload.json()['avatar']['avatar_id']
                async with asyncio.timeout(10):
                    while service.get('same-account', avatar_id)['status'] != 'ready':
                        await asyncio.sleep(.01)
                self.assertEqual(provider.calls, 3)
                self.assertIsNone((await client.get(prefix + '/current', headers=headers)).json()['avatar'])
                choice = await client.put(prefix + '/selection', headers=headers,
                    json={'avatar_id': avatar_id, 'selection_version': 0})
                self.assertEqual(choice.status_code, 200)
                await sync.poll_once()
                self.assertEqual(bridge.state['avatar_status'], 'ready')
                self.assertEqual(bridge.state['avatar']['avatar_id'], avatar_id)
                for frame, url in bridge.state['avatar']['frames'].items():
                    remote = await client.get(prefix + '/' + avatar_id + '/assets/' + frame + '.png', headers=headers)
                    self.assertEqual(bridge._avatar_assets[url], remote.content)
                self.assertNotIn('test-private-key', str(bridge.state))
                self.assertNotIn('/users/', str(bridge.state['avatar']))
                await sync.close()
                offline_bridge = KioskBridge()
                restored = AvatarSync('http://test', 'same-account', 'test-private-key', offline_bridge,
                                     client=client, cache_root=root / 'pi')
                try:
                    await restored.load_cache()
                    self.assertEqual(offline_bridge.state['avatar']['avatar_id'], avatar_id)
                    cleared = await client.put(prefix + '/selection', headers=headers,
                        json={'avatar_id': None, 'selection_version': 1})
                    self.assertEqual(cleared.status_code, 200)
                    await restored.poll_once()
                    self.assertIsNone(offline_bridge.state['avatar'])
                    self.assertEqual(offline_bridge._avatar_assets, {})
                    self.assertEqual(provider.calls, 3)
                finally:
                    await restored.close()
            finally:
                await sync.close()
                await client.aclose()
                await service.shutdown()


if __name__ == '__main__':
    unittest.main()
