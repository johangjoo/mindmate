import asyncio
import base64
from email.parser import BytesParser
from email.policy import default
import hashlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
import zlib

import httpx
from PIL import Image, ImageDraw

from server.avatar_prompts import MODEL
from server.avatar_service import (AvatarError, AvatarService, OpenAIImageProvider, MAX_UPLOAD_BYTES,
                                   normalize_frame, normalize_upload, owner_key)


def png(*, size=(256, 256), opaque=False, empty=False, colour=(50, 100, 150, 255)):
    image = Image.new('RGBA', size, (255, 255, 255, 255) if opaque else (0, 0, 0, 0))
    if not empty:
        ImageDraw.Draw(image).rectangle((size[0]//4, size[1]//8, size[0]*3//4, size[1]*7//8), fill=colour)
    output = io.BytesIO()
    image.save(output, 'PNG')
    return output.getvalue()


class FakeProvider:
    def __init__(self, fail_at=None):
        self.calls = []
        self.fail_at = fail_at
        self.gate = None

    async def generate(self, image_png, prompt, *, safety_identifier):
        self.calls.append((image_png, prompt, safety_identifier))
        if self.gate:
            await self.gate.wait()
        if len(self.calls) == self.fail_at:
            raise AvatarError(503, 'image_service_rejected')
        return png(colour=(50 + len(self.calls), 100, 150, 255))


async def settled(service, user, avatar_id):
    for _ in range(300):
        result = service.get(user, avatar_id)
        if result['status'] in ('ready', 'error'):
            return result
        await asyncio.sleep(.01)
    raise AssertionError('mock generation timeout')


class AvatarServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.provider = FakeProvider()
        self.service = AvatarService(self.tmp.name, self.provider)

    async def asyncTearDown(self):
        await self.service.shutdown()
        self.tmp.cleanup()

    async def submit(self, user='alice', key=None, name='캐릭터'):
        result = await self.service.submit(user, name, png(), key or str(uuid4()))
        return result['avatar']

    async def ready(self, user='alice'):
        record = await self.submit(user)
        return await settled(self.service, user, record['avatar_id'])

    async def test_ready_assets_have_fixed_canvas_and_same_idle_anchor(self):
        ready = await self.ready()
        self.assertEqual((ready['status'], ready['progress'], ready['revision']), ('ready', 3, 1))
        self.assertEqual(len(self.provider.calls), 3)
        self.assertEqual(self.provider.calls[1][0], self.provider.calls[2][0])
        self.assertEqual(self.provider.calls[0][2], owner_key('alice'))
        self.assertEqual(self.service.current('alice'), {'avatar': None, 'selection_version': 0})
        for frame, meta in ready['frames'].items():
            content = self.service.asset('alice', ready['avatar_id'], frame)
            self.assertEqual(hashlib.sha256(content).hexdigest(), meta['sha256'])
            self.assertEqual(Image.open(io.BytesIO(content)).size, (768, 768))
            self.assertEqual(meta['bytes'], len(content))
        files = [p.name for p in Path(self.tmp.name).rglob('*') if p.is_file()]
        self.assertCountEqual(files, ['index.json', 'idle.png', 'talk_1.png', 'talk_2.png'])

    async def test_idempotency_duplicate_conflict_and_deleted_tombstone(self):
        key = str(uuid4())
        first = await self.submit(key=key)
        again = await self.submit(key=key)
        self.assertEqual(first['avatar_id'], again['avatar_id'])
        with self.assertRaisesRegex(AvatarError, 'idempotency_conflict'):
            await self.submit(key=key, name='changed')
        ready = await settled(self.service, 'alice', first['avatar_id'])
        self.service.delete('alice', ready['avatar_id'])
        with self.assertRaisesRegex(AvatarError, 'avatar_deleted'):
            await self.submit(key=key)
        self.assertEqual(len(self.provider.calls), 3)

    async def test_concurrent_same_request_is_single_job(self):
        key = str(uuid4())
        a, b = await asyncio.gather(self.submit(key=key), self.submit(key=key))
        self.assertEqual(a['avatar_id'], b['avatar_id'])
        await settled(self.service, 'alice', a['avatar_id'])
        self.assertEqual(len(self.provider.calls), 3)

    async def test_partial_failure_never_replaces_selection_or_exposes_frames(self):
        old = await self.ready()
        self.service.select('alice', {'avatar_id': old['avatar_id'], 'selection_version': 0})
        self.provider.fail_at = 5
        second = await self.ready()
        self.assertEqual((second['status'], second['progress'], second['error']), ('error', 1, 'image_service_rejected'))
        self.assertEqual(second['frames'], {})
        self.assertEqual(self.service.current('alice')['avatar']['avatar_id'], old['avatar_id'])
        self.assertFalse((Path(self.tmp.name) / owner_key('alice') / second['avatar_id']).exists())
        with self.assertRaisesRegex(AvatarError, 'avatar_not_ready'):
            self.service.select('alice', {'avatar_id': second['avatar_id'], 'selection_version': 1})

    async def test_selection_cas_owner_isolation_and_selected_delete(self):
        ready = await self.ready()
        selection = self.service.select('alice', {'avatar_id': ready['avatar_id'], 'selection_version': 0})
        self.assertEqual(selection['selection_version'], 1)
        with self.assertRaisesRegex(AvatarError, 'selection_conflict'):
            self.service.select('alice', {'avatar_id': None, 'selection_version': 0})
        for fn, args in ((self.service.get, (ready['avatar_id'],)),
                         (self.service.asset, (ready['avatar_id'], 'idle')),
                         (self.service.delete, (ready['avatar_id'],))):
            with self.assertRaisesRegex(AvatarError, 'avatar_not_found'):
                fn('bob', *args)
        result = self.service.delete('alice', ready['avatar_id'])
        self.assertEqual(result, dict(deleted=True, selection=None, selection_version=2))
        self.assertEqual(self.service.current('alice'), dict(avatar=None, selection_version=2))

    async def test_busy_queue_and_delete_in_progress(self):
        self.provider.gate = asyncio.Event()
        first = await self.submit()
        with self.assertRaisesRegex(AvatarError, 'avatar_busy'):
            await self.submit()
        with self.assertRaisesRegex(AvatarError, 'avatar_busy'):
            self.service.delete('alice', first['avatar_id'])
        for user in ('bob', 'charlie', 'dora'):
            await self.submit(user)
        with self.assertRaisesRegex(AvatarError, 'avatar_queue_full'):
            await self.submit('eve')
        self.assertLessEqual(len(self.provider.calls), 1)

    async def test_restart_marks_interrupted_without_retry(self):
        self.provider.gate = asyncio.Event()
        first = await self.submit()
        second = await self.submit('bob')
        await self.service.shutdown()
        # Simulate a process that died before it persisted its interrupted state.
        path = Path(self.tmp.name) / owner_key('alice') / 'index.json'
        data = json.loads(path.read_text('utf-8'))
        data['avatars'][first['avatar_id']]['status'] = 'generating'
        path.write_text(json.dumps(data), encoding='utf-8')
        fresh_provider = FakeProvider()
        restarted = AvatarService(self.tmp.name, fresh_provider)
        await restarted.start()
        try:
            for user, record in [('alice', first), ('bob', second)]:
                self.assertEqual(restarted.get(user, record['avatar_id'])['error'], 'generation_interrupted')
            self.assertEqual(fresh_provider.calls, [])
        finally:
            await restarted.shutdown()

    async def test_shutdown_does_not_hang_when_disk_error_prevents_error_record(self):
        self.provider.gate = asyncio.Event()
        await self.submit()
        await self.submit('bob')
        for _ in range(100):
            if self.provider.calls:
                break
            await asyncio.sleep(.001)
        with patch.object(self.service, '_failed', side_effect=OSError('disk unavailable')):
            await asyncio.wait_for(self.service.shutdown(), timeout=.5)
        self.assertFalse(self.service._pending)
        self.assertFalse(self.service._queue)

    async def test_upload_validation_and_five_record_limit(self):
        for bad in (b'<svg/>', b'GIF89a', b'', b'x' * (MAX_UPLOAD_BYTES + 1)):
            with self.assertRaises(AvatarError):
                await self.service.submit('alice', 'name', bad, str(uuid4()))
        with self.assertRaisesRegex(AvatarError, 'invalid_idempotency_key'):
            await self.service.submit('alice', 'name', png(), 'not-a-uuid')
        self.assertEqual(self.provider.calls, [])
        for _ in range(5):
            await self.ready()
        with self.assertRaisesRegex(AvatarError, 'avatar_limit_reached'):
            await self.submit()

    async def test_asset_integrity_and_path_validation(self):
        ready = await self.ready()
        for bad in ('../index.json', 'A'*32, 'x'):
            with self.assertRaises(AvatarError):
                self.service.get('alice', bad)
        path = Path(self.tmp.name) / owner_key('alice') / ready['avatar_id'] / 'idle.png'
        path.write_bytes(b'changed')
        with self.assertRaisesRegex(AvatarError, 'avatar_storage_error'):
            self.service.asset('alice', ready['avatar_id'], 'idle')


class ImageValidationTests(unittest.TestCase):
    def test_upload_is_resized_metadata_stripped_and_pixel_bomb_rejected(self):
        image = Image.new('RGB', (1800, 1000))
        output = io.BytesIO()
        exif = Image.Exif()
        exif[270] = 'private metadata'
        image.save(output, 'JPEG', exif=exif)
        result = Image.open(io.BytesIO(normalize_upload(output.getvalue())))
        self.assertEqual(result.size, (1536, 853))
        self.assertEqual(result.getexif(), {})
        # A valid PNG header claiming >25M pixels must fail before raster allocation.
        bomb = bytearray(png())
        bomb[16:24] = struct.pack('>II', 5001, 5001)
        bomb[29:33] = struct.pack('>I', zlib.crc32(bomb[12:29]) & 0xffffffff)
        with self.assertRaisesRegex(AvatarError, 'image_too_large'):
            normalize_upload(bytes(bomb))

    def test_true_transparency_and_nonempty_content_required(self):
        for value, error in ((png(opaque=True), 'transparent_background_required'),
                             (png(empty=True), 'empty_character')):
            with self.assertRaisesRegex(AvatarError, error):
                normalize_frame(value)
        normalized = Image.open(io.BytesIO(normalize_frame(png(size=(512, 256)))))
        self.assertEqual(normalized.size, (768, 768))
        self.assertIsNone(normalized.crop((0, 0, 768, 192)).getbbox())


class OpenAIImageProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixed_parameters_single_request_and_bounded_failure_no_retry(self):
        calls = []
        def handle(request):
            calls.append(request)
            return httpx.Response(200, json={'data': [{'b64_json': base64.b64encode(png()).decode()}]})
        provider = OpenAIImageProvider(transport=httpx.MockTransport(handle))
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'fake-test-key'}):
            result = await provider.generate(png(), 'fixed prompt', safety_identifier='a'*64)
        self.assertEqual(result, png())
        self.assertEqual(len(calls), 1)
        body = calls[0].content
        message = BytesParser(policy=default).parsebytes(
            b'Content-Type: ' + calls[0].headers['content-type'].encode() + b'\r\n\r\n' + body)
        fields = {part.get_param('name', header='content-disposition'): part.get_payload(decode=True)
                  for part in message.iter_parts()}
        for field, expected in {'model': MODEL, 'quality': 'high', 'complexity': 'medium',
                                'size': '1024x1024', 'background': 'transparent',
                                'output_format': 'png', 'n': '1', 'prompt': 'fixed prompt',
                                'safety_identifier': 'a'*64}.items():
            self.assertEqual(fields[field], expected.encode(), field)
        self.assertEqual(fields['image'], png())
        self.assertNotIn(b'input_fidelity', body)
        attempts = []
        def failed(request):
            attempts.append(request)
            return httpx.Response(503, text='private upstream error')
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'fake-test-key'}):
            with self.assertRaisesRegex(AvatarError, '^image_service_rejected$'):
                await OpenAIImageProvider(transport=httpx.MockTransport(failed)).generate(png(), 'prompt', safety_identifier='a'*64)
        self.assertEqual(len(attempts), 1)

    async def test_response_limit_and_timeout_are_not_retried(self):
        attempts = []
        def oversized(request):
            attempts.append(request)
            return httpx.Response(200, content=b'x'*101)
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'fake-test-key'}), patch('server.avatar_service.MAX_RESPONSE_BYTES', 100):
            with self.assertRaisesRegex(AvatarError, 'image_response_too_large'):
                await OpenAIImageProvider(transport=httpx.MockTransport(oversized)).generate(png(), 'prompt', safety_identifier='a'*64)
        self.assertEqual(len(attempts), 1)
        def timed_out(request):
            attempts.append(request)
            raise httpx.ReadTimeout('private request detail', request=request)
        with patch.dict('os.environ', {'OPENAI_API_KEY': 'fake-test-key'}):
            with self.assertRaisesRegex(AvatarError, '^generation_timeout$'):
                await OpenAIImageProvider(transport=httpx.MockTransport(timed_out)).generate(png(), 'prompt', safety_identifier='a'*64)
        self.assertEqual(len(attempts), 2)

    async def test_provider_errors_are_safe_codes(self):
        for status, code in ((400, 'image_request_rejected'), (401, 'image_service_auth_failed'),
                             (403, 'image_service_access_denied'), (429, 'image_service_rate_limited')):
            def handler(request):
                return httpx.Response(status, text='private upstream body')
            with patch.dict('os.environ', {'OPENAI_API_KEY': 'fake-test-key'}):
                with self.assertRaisesRegex(AvatarError, '^'+code+'$'):
                    await OpenAIImageProvider(transport=httpx.MockTransport(handler)).generate(png(), 'prompt', safety_identifier='a'*64)


if __name__ == '__main__':
    unittest.main()
