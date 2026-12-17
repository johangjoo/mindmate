"""Local-only recording window tests. No camera, account, or microphone use."""
import asyncio
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from mindmate_app import app, build_portable, launch, studio
from ui_bridge import Headers, Request, Response


class Local:
    def respond(self, code, text):
        return Response(code, 'Test', Headers(), text.encode())


class StudioWindowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.window = studio.StudioWindow(self.root)
        self.window.port = studio.STUDIO_PORT
        self.addAsyncCleanup(self.window.close)

    def get(self, path, *, window=None, site=None, host=None, origin=None):
        window = window or self.window
        headers = Headers({'Host': host or f'127.0.0.1:{window.port}'})
        if site:
            headers['Sec-Fetch-Site'] = site
        if origin:
            headers['Origin'] = origin
        return window._http_request(Local(), Request(path, headers))

    def test_initial_state_is_idle_and_assets_are_isolated(self):
        state = self.window.state
        self.assertEqual('idle', state['mode'])
        self.assertFalse(any(state[k] for k in ('camera_enabled', 'wake_enabled', 'auto_enabled')))
        self.assertFalse(self.window.camera.worker)
        self.assertFalse(self.window.engine)
        normal = app.ProductWindow(self.root)
        self.assertFalse(any(k.startswith('studio_') for k in normal.state))
        self.assertNotIn(b'studio.js', self.get('/', window=normal).body)
        self.assertEqual(self.get('/product').body, b'mindmate-studio-1')
        for name in ('studio.css', 'studio.js'):
            self.assertEqual(404, self.get('/'+name, window=normal).status_code)
            self.assertIn(name.encode(), self.get('/').body)
            self.assertEqual('no-store', self.get('/'+name).headers['Cache-Control'])
        for name in ('studio.html', 'studio.py', '../studio.py', 'settings.json'):
            self.assertEqual(404, self.get('/'+name).status_code)
        for site in ('cross-site', 'same-site'):
            self.assertEqual(403, self.get('/studio.js', site=site).status_code)
        self.assertEqual(403, self.get('/', host='localhost:18780').status_code)
        self.assertEqual(403, self.get('/ws', origin='http://127.0.0.1:18779').status_code)
        self.assertIsNone(self.get('/ws', origin='http://127.0.0.1:18780'))

    def test_studio_frames_require_same_origin_and_enabled_camera(self):
        preview = self.window.camera.studio_preview = Mock(return_value=b'annotated')
        path = '/studio-preview.jpg'
        self.assertEqual(404, self.get(path, site='same-origin').status_code)
        self.window.update(camera_enabled=True)
        self.assertEqual(404, self.get(path).status_code)
        self.assertEqual(403, self.get(path, site='cross-site').status_code)
        preview.assert_not_called()
        frame = self.get(path, site='same-origin')
        self.assertEqual(frame.body, b'annotated')
        self.assertEqual(frame.headers['Cache-Control'], 'no-store')
        self.assertEqual(frame.headers['Content-Type'], 'image/jpeg')
        preview.return_value = None
        self.assertEqual(404, self.get(path, site='same-origin').status_code)

    async def test_wake_matching_and_clearing_does_not_save_or_end_session(self):
        w = self.window
        w.update(wake_enabled=True, wake_status='ready')
        w.studio_event('wake', '별비차')
        timeout = w._partial_timer
        self.assertFalse(w.state['studio_match'])
        w.studio_event('wake_match', '별빛아')
        self.assertTrue(timeout.cancelled())
        w.update(mode='connecting', wake_status='off')
        self.assertEqual(w.state['studio_wake'], '별비차')
        self.assertEqual(w.state['studio_match'], '별빛아')
        w.studio_event('user', '어제 어디까지 했지?')
        w.studio_event('assistant', '2장')
        w.studio_event('assistant', '2장까지 봤어.')
        self.assertEqual(w.state['studio_assistant'], '2장까지 봤어.')
        w.update(mode='speaking', auto_enabled=True, studio_task='보고서 제출')
        self.assertTrue(await w._pi_command(dict(type='clear_captions')))
        self.assertTrue(all(w.state[k] == '' for k in studio.EMPTY_CAPTIONS))
        self.assertEqual(w.state['mode'], 'speaking')
        self.assertEqual(w.state['studio_task'], '보고서 제출')
        self.assertFalse(list(self.root.iterdir()))
        w.update(auto_enabled=False)
        self.assertEqual(w.state['studio_task'], '')

    async def test_unmatched_words_expire_and_next_session_starts_clean(self):
        w = self.window
        w.studio_event('wake', '시험')
        timer = w._partial_timer
        self.assertTrue(timer.when() > asyncio.get_running_loop().time())
        w._expire_partial()
        self.assertTrue(timer.cancelled())
        self.assertEqual(w.state['studio_wake'], '')
        w.studio_event('assistant', '이전 답변')
        w.studio_event('user', '이전 질문')
        w.studio_event('unknown', 'test')
        w.update(mode='connecting')
        self.assertEqual(w.state['studio_assistant'], '')
        self.assertEqual(w.state['studio_user'], '')
        self.assertNotIn('studio_unknown', w.state)

    async def test_launcher_uses_dedicated_address_and_rejects_product_port(self):
        window = AsyncMock()
        with patch.object(studio, 'StudioWindow', return_value=window), patch.object(app,'product_environment'), \
                patch.object(launch, 'open_window') as opened:
            await launch.run(studio=True)
            window.start.assert_awaited_once_with(studio.STUDIO_PORT)
            opened.assert_called_once_with('http://127.0.0.1:18780/')
            window.serve_window.assert_awaited_once()
            window.start.side_effect = OSError('occupied')
            with patch.object(launch.urllib.request, 'build_opener') as existing:
                response = existing.return_value.open.return_value.__enter__.return_value
                response.geturl.return_value = 'http://127.0.0.1:18780/product'
                response.read.return_value = b'mindmate-product-1'
                with self.assertRaises(OSError):
                    await launch.run(studio=True)
                opened.assert_called_once()
                response.read.return_value = b'mindmate-studio-1'
                await launch.run(studio=True)
                self.assertEqual(opened.call_count, 2)

    def test_studio_has_its_own_package_and_launcher(self):
        output = self.root / 'recording.zip'
        build_portable.build(output=output, studio=True)
        with zipfile.ZipFile(output) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(set(z.namelist()), {'MindMateStudio/'+n for n in
                (*build_portable.FILES, *build_portable.STUDIO_FILES, 'Studio.cmd', 'Setup.cmd')})
            self.assertIn(b'--studio', z.read('MindMateStudio/mindmate_app/Studio.cmd'))
            self.assertIn(b'mindmate_app\\Studio.cmd', z.read('MindMateStudio/Studio.cmd'))
