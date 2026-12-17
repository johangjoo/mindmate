"""Offline checks for the notebook and its installed portable app copies."""
import importlib.util
import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from pc_test_app.backend import Desk


MODEL = 'qwen-1.7b'
ROOT = Path(__file__).resolve().parents[1]


def clients():
    for folder in ('', 'MindMateProduct', 'MindMateStudio'):
        path = ROOT / folder / 'src/tts_client.py'
        if folder and not path.parent.parent.exists():
            continue
        name = '_tts_test_' + folder
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {name: module}):
            spec.loader.exec_module(module)
        yield module, module.CosyVoiceTTSClient('https://example.invalid', tts_model=MODEL)


class EngineContract(unittest.IsolatedAsyncioTestCase):
    async def test_health_requires_matching_engine_if_reported(self):
        for module, client in clients():
            for fields in ({}, {'loaded_model': MODEL}, {'loaded_model': 'voxcpm2'},
                           {'loaded_model': None}, {'loaded_model': ''}):
                with self.subTest(module=module.__name__, fields=fields):
                    data = dict(status='ready', **fields)
                    response = io.BytesIO(json.dumps(data).encode())
                    with patch.object(module, 'urlopen', return_value=response) as http:
                        if fields.get('loaded_model', MODEL) == MODEL:
                            self.assertEqual(await client.verify(), data)
                        else:
                            with self.assertRaises(module.TTSModelMismatchError):
                                await client.verify()
                        query = urlsplit(http.call_args.args[0].full_url).query
                        self.assertEqual(parse_qs(query)['tts_model'], [MODEL])

    async def test_wire_model_required_and_explicit_engine_checked_before_pcm(self):
        for module, client in clients():
            for wire, engine in ((MODEL, MODEL), (MODEL, None), (MODEL, 'cosyvoice'),
                                 (MODEL, 'voxcpm2'), ('qwen-0.6b', MODEL), (None, MODEL)):
                with self.subTest(module=module.__name__, wire=wire, engine=engine):
                    response = io.BytesIO(b'\0\0')
                    response.headers = {'X-Sample-Rate': '24000'}
                    if wire is not None:
                        response.headers['X-TTS-Model'] = wire
                    if engine is not None:
                        response.headers['X-TTS-Engine'] = engine
                    with patch.object(module, 'urlopen', return_value=response) as http:
                        stream = client.stream_pcm('test')
                        if wire == MODEL and engine in (None, MODEL):
                            self.assertEqual([b async for b in stream], [b'\0\0'])
                        else:
                            with self.assertRaises(module.TTSModelMismatchError):
                                await anext(stream)
                        self.assertEqual(json.loads(http.call_args.args[0].data)['tts_model'], MODEL)


class NotebookVoices(unittest.IsolatedAsyncioTestCase):
    async def test_manual_clone_uses_each_modes_own_recording(self):
        calls = []

        async def record(desk):
            calls.append((desk._session_mode, desk.tts_options()))

        desk = Desk(session_runner=record)
        desk.fixed_tts_model = MODEL
        desk.voice_library = AsyncMock()
        desk.voice_sync = 'ready'
        desk.voice_library.list.return_value = {'voices': [
            dict(voice_id=letter * 32, status='ready', revision=7) for letter in 'ab']}
        for mode, letter, revision in [('realtime', 'a', 2), ('live', 'b', 4)]:
            desk.conversation_mode = mode
            desk.save_voice_profile(mode, dict(desk.voice_profile(), kind='cloned_tts'))
            await desk.select_clone_locally(dict(voice_id=letter * 32, revision=revision,
                                                 tts_model='qwen-0.6b'), mode)
        for mode in ('realtime', 'live'):
            desk.conversation_mode = mode
            self.assertTrue(desk.start_session())
            await desk.session_task
        self.assertEqual(calls, [
            ('realtime', dict(tts_model=MODEL, custom_voice_id='a'*32, custom_voice_revision=2)),
            ('live', dict(tts_model=MODEL, custom_voice_id='b'*32, custom_voice_revision=4))])

    async def test_default_and_stale_model_command(self):
        desk = Desk()
        desk.fixed_tts_model = MODEL
        self.assertEqual(desk.tts_options(), dict(tts_model=MODEL, custom_voice_id=None,
                                                 custom_voice_revision=None))
        with self.assertRaises(ValueError):
            await desk.command(dict(type='tts_model', model='cosyvoice'))
        self.assertEqual(desk.effective_tts_model, MODEL)

    async def test_reminder_uses_realtime_reference_without_editing_live_choice(self):
        calls = []

        async def record(desk):
            calls.append((desk._session_mode, desk.tts_options()))

        desk = Desk(session_runner=record)
        prefs = desk.ensure_voice_preferences()
        selected = dict(voice_id='a'*32, revision=3, tts_model='qwen-0.6b')
        prefs.save('realtime', dict(prefs.profile('realtime'), kind='cloned_tts',
                                   tts_model=selected['tts_model'], selection=selected))
        prefs.save('live', dict(prefs.profile('live'), kind='prompt', prompt_voice_id='voice_test'))
        original = prefs.snapshot()
        desk.fixed_tts_model = MODEL
        desk.conversation_mode = 'live'
        self.assertEqual(desk.voice_profile(), dict(original['live'], tts_model=MODEL))
        self.assertTrue(desk.start_session(notification={'synthetic': True}))
        await desk.session_task
        self.assertEqual(calls, [('realtime', dict(tts_model=MODEL, custom_voice_id='a'*32,
                                                  custom_voice_revision=3))])
        self.assertEqual(prefs.snapshot(), original)
