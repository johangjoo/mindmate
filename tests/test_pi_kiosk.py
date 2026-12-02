from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from pi_settings import PiSettings
from ui_bridge import KioskBridge, wait_for_wake
from websockets.asyncio.client import connect


async def until(predicate):
    async with asyncio.timeout(3):
        while not predicate():
            await asyncio.sleep(.01)


class PiSettingsTests(unittest.TestCase):
    def test_defaults_and_atomic_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            store = PiSettings(Path(directory) / 'settings.json')
            self.assertEqual(store.load(), dict(memory_enabled=True, proactive_frequency='high'))
            store.save(dict(memory_enabled=False, proactive_frequency='low'))
            self.assertEqual(store.load(), dict(memory_enabled=False, proactive_frequency='low'))
            self.assertEqual(len(list(Path(directory).iterdir())), 1)

    def test_rejected_or_failed_save_preserves_previous_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            store = PiSettings(Path(directory) / 'settings.json')
            original = dict(memory_enabled=False, proactive_frequency='medium')
            store.save(original)
            for value in (dict(memory_enabled=1, proactive_frequency='high'),
                          dict(memory_enabled=True, proactive_frequency='frequent'),
                          dict(original, api_key='must-not-save')):
                with self.assertRaises(ValueError):
                    store.save(value)
            with patch('pi_settings.os.replace', side_effect=OSError('disk')):
                with self.assertRaises(OSError):
                    store.save(dict(memory_enabled=True, proactive_frequency='high'))
            self.assertEqual(store.load(), original)
            self.assertEqual(len(list(Path(directory).iterdir())), 1)

    def test_corrupt_settings_never_enable_saving(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.json'
            path.write_text('{', encoding='utf-8')
            ui = KioskBridge(pi_mode=True, settings_path=path)
            self.assertFalse(ui.state['memory_enabled'])
            self.assertIn('설정을 읽지 못해', ui.state['notice'])


class PiBridgeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / 'pi.json'
        self.ui = KioskBridge(pi_mode=True, settings_path=self.path)
        self.ui.update(mode='idle')
        await self.ui.start(port=0)
        self.origin = f'http://127.0.0.1:{self.ui.port}'
        self.url = f'ws://127.0.0.1:{self.ui.port}/ws'

    async def asyncTearDown(self):
        await self.ui.close()
        self.directory.cleanup()

    async def command(self, message):
        async with connect(self.url, origin=self.origin) as client:
            await client.recv()
            await client.send(json.dumps(message))
            return json.loads(await client.recv())

    async def test_settings_persist_reconnect_and_character_change_rejected(self):
        response = await self.command(dict(type='set_memory_enabled', enabled=False))
        self.assertFalse(response['memory_enabled'])
        response = await self.command(dict(type='set_proactive_frequency', frequency='low'))
        self.assertEqual(response['proactive_frequency'], 'low')
        again = KioskBridge(pi_mode=True, settings_path=self.path)
        self.assertFalse(again.state['memory_enabled'])
        self.assertEqual(again.state['proactive_frequency'], 'low')
        self.assertEqual(again.state['tts_model'], 'qwen-1.7b')
        response = await self.command(dict(type='set_character', character_id='cooking'))
        self.assertEqual(response['type'], 'error')
        self.assertIsNone(self.ui.take_character_request())

    async def test_only_valid_idle_commands_change_settings(self):
        for message in (dict(type='set_memory_enabled', enabled='false'),
                        dict(type='set_proactive_frequency', frequency='bad'),
                        dict(type='set_proactive_frequency', frequency=[])):
            self.assertEqual((await self.command(message))['type'], 'error')
        self.assertFalse(self.path.exists())
        self.ui.update(mode='listening')
        for message in (dict(type='set_memory_enabled', enabled=False),
                        dict(type='request_scene_analysis'),
                        dict(type='set_gesture_test', enabled=True)):
            self.assertEqual((await self.command(message))['type'], 'error')
        self.assertTrue(self.ui.state['memory_enabled'])
        self.assertFalse(self.ui.take_scene_request())

    async def test_synced_frequency_requires_confirmed_server_result(self):
        self.ui.update(frequency_settings_version=None)
        self.assertIn('frequency_settings_version', self.ui.state)
        self.ui.save_server_frequency = AsyncMock(side_effect=ValueError('unavailable'))
        response = await self.command(dict(type='set_proactive_frequency', frequency='low', settings_version=1))
        self.assertEqual(response['type'], 'error')
        self.ui.save_server_frequency.assert_awaited_once_with('low', 1)
        self.assertEqual(self.ui.state['proactive_frequency'], 'high')
        self.assertFalse(self.path.exists())

    async def test_manual_scene_request_consumed_once(self):
        self.assertEqual((await self.command(dict(type='request_scene_analysis')))['type'], 'state')
        self.assertTrue(self.ui.take_scene_request())
        self.assertFalse(self.ui.take_scene_request())
        self.ui.update(scene_status='analyzing')
        self.assertEqual((await self.command(dict(type='request_scene_analysis')))['type'], 'error')
        self.assertFalse(self.ui.take_scene_request())

    async def test_save_failure_keeps_in_memory_selection(self):
        with patch.object(self.ui.settings, 'save', side_effect=OSError('disk')):
            self.assertEqual((await self.command(dict(type='set_memory_enabled', enabled=False)))['type'], 'error')
        self.assertTrue(self.ui.state['memory_enabled'])

    async def test_scene_and_preview_share_camera_and_wake_cancels(self):
        wake = asyncio.get_running_loop().create_future()
        async def detect():
            return await wake
        camera = SimpleNamespace(start=Mock(), close=Mock(), display_state=lambda:'ready',
            latest_frame=lambda:dict(jpeg='YWJj', captured_at=time.monotonic()))
        scene = SimpleNamespace(needs_camera=False, cancel=AsyncMock())
        async def tick(cam):
            if self.ui.take_scene_request():
                scene.needs_camera = True
        scene.tick = AsyncMock(side_effect=tick)
        factory = Mock(return_value=camera)
        self.ui._scene_requested = True
        task = asyncio.create_task(wait_for_wake(SimpleNamespace(wait_for_wake_phrase=detect),
            self.ui, gesture_factory=factory, scene=scene))
        try:
            await until(lambda: camera.start.called)
            self.assertIsNone(self.ui.state.get('camera_preview'))
            self.ui.update(gesture_test=True)
            await until(lambda: self.ui.state.get('camera_preview'))
            self.assertEqual(self.ui.state['camera_preview'], 'data:image/jpeg;base64,YWJj')
            self.ui.update(gesture_test=True)
            await asyncio.sleep(.15)
            factory.assert_called_once()
            self.assertTrue(camera.share_frames)
            wake.set_result('wake')
            self.assertEqual(await task, 'wake')
            scene.cancel.assert_awaited_once_with('conversation_started')
            camera.close.assert_called_once()
            self.assertIsNone(self.ui.state['camera_preview'])
            self.assertFalse(self.ui.state['gesture_test'])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_automatic_camera_preview_is_optional_and_survives_wake(self):
        wake = asyncio.get_running_loop().create_future()
        async def detect():
            return await wake
        camera = SimpleNamespace(start=Mock(), close=Mock(), display_state=lambda:'ready',
            latest_frame=Mock(side_effect=lambda:dict(jpeg='YWJj', captured_at=time.monotonic())))
        runtime = SimpleNamespace(camera=camera, take_offer=Mock(return_value=None))
        factory = Mock()
        task = asyncio.create_task(wait_for_wake(SimpleNamespace(wait_for_wake_phrase=detect),
            self.ui, gesture_factory=factory, proactive=runtime))
        try:
            await until(lambda: runtime.take_offer.called)
            camera.latest_frame.assert_not_called()
            self.ui.update(gesture_test=True)
            await until(lambda: self.ui.state.get('camera_preview'))
            self.ui.update(gesture_test=False)
            await until(lambda: self.ui.state.get('camera_preview') is None)
            runtime.take_offer.return_value = object()
            self.assertEqual(await task, '__proactive__')
            factory.assert_not_called()
            camera.start.assert_not_called()
            camera.close.assert_not_called()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


if __name__ == '__main__':
    unittest.main()
