"""Synthetic transport and reminder checks, without network or audio devices."""
import asyncio
from dataclasses import FrozenInstanceError
from datetime import datetime
from email.message import Message
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from proactive.opener import ReminderOpener
from proactive.playback import play_reminder
from proactive.policy import reminder_text
from proactive.runtime import ProactiveRuntime
from tts_client import CosyVoiceTTSClient, TTSModelMismatchError


class QwenLanguageTests(unittest.IsolatedAsyncioTestCase):
    def client(self, model='qwen-1.7b'):
        return CosyVoiceTTSClient('https://example.invalid', tts_model=model,
                                  custom_voice_id='a'*32, custom_voice_revision=7)

    def headers(self, model, *languages):
        headers = Message()
        headers['X-TTS-Model'] = model
        headers['X-Sample-Rate'] = '24000'
        headers['X-Voice-ID'] = 'a'*32
        headers['X-Voice-Revision'] = '7'
        for language in languages:
            headers['X-Response-Language'] = language
        return headers

    async def test_language_selection_preserves_raw_text_and_reference(self):
        for model in ('qwen-0.6b', 'qwen-1.7b'):
            original = self.client(model)
            for code in ('ko', 'en', 'ja', 'zh', 'auto'):
                with self.subTest(model=model, code=code):
                    client = original.with_response_language(code)
                    self.assertIsNot(client, original)
                    self.assertEqual(original.response_language, 'ko')
                    raw = '  3.5 / 午後の予定  '
                    response = io.BytesIO(b'pcm')
                    response.headers = self.headers(model, code)
                    with patch('tts_client.urlopen', return_value=response) as opened:
                        self.assertEqual([b'pcm'], [c async for c in client.stream_pcm(raw)])
                    self.assertEqual(json.loads(opened.call_args.args[0].data), dict(
                        text=raw, response_language=code, tts_model=model, character_id='study',
                        custom_voice_id='a'*32, custom_voice_revision=7))
                    self.assertTrue(response.closed)

    async def test_no_samples_allowed_before_header_match(self):
        original = self.client()
        for code, received in (('ko', ('en',)), ('ja', ()), ('en', ('ko',)),
                               ('zh', ('zh', 'en')), ('auto', ()), ('auto', ('ko',))):
            with self.subTest(code=code, received=received):
                response = Mock(headers=self.headers(original.tts_model, *received))
                with patch('tts_client.urlopen', return_value=response), self.assertRaises(TTSModelMismatchError):
                    _ = [c async for c in original.with_response_language(code).stream_pcm('x')]
                response.read.assert_not_called()
                response.close.assert_called_once()

    async def test_korean_legacy_response_and_cosyvoice_unchanged(self):
        for client in (self.client(), CosyVoiceTTSClient('https://example.invalid').with_response_language('ja')):
            response = io.BytesIO(b'ok')
            response.headers = (self.headers(client.tts_model) if client.custom_voice_id
                                else {'X-Sample-Rate': '24000'})
            with patch('tts_client.urlopen', return_value=response) as opened:
                self.assertEqual([b'ok'], [c async for c in client.stream_pcm('x')])
            body = json.loads(opened.call_args.args[0].data)
            if client.custom_voice_id:
                self.assertEqual(body['response_language'], 'ko')
            else:
                self.assertEqual(body, dict(text='x', character_id='study', tts_model='cosyvoice'))

    def test_rejects_invalid_codes_and_mutation(self):
        client = self.client()
        with self.assertRaises(FrozenInstanceError):
            client.response_language = 'ja'
        for bad in ('', 'JP', 'Ko', 'ja ', 'zh-CN', None, True, [], {}):
            with self.assertRaises(ValueError):
                client.with_response_language(bad)


class ReminderLanguageTests(unittest.IsolatedAsyncioTestCase):
    now = datetime.fromisoformat('2026-12-07T09:00:00+09:00')
    task = dict(timezone='Asia/Seoul', due_date='2026-12-08', due_time='14:30', title='Meeting')

    def test_localized_reminder_and_followup_fallback(self):
        for language, tomorrow, yesterday in [('ja', '明日', '昨日'), ('en', 'tomorrow', 'yesterday'),
                                               ('zh', '明天', '昨天')]:
            with self.subTest(language=language):
                reminder = reminder_text(self.task, self.now, response_language=language)
                followup = reminder_text(dict(self.task, kind='followup', due_date='2026-12-06'),
                                         self.now, response_language=language)
                self.assertIn(tomorrow, reminder)
                self.assertIn(yesterday, followup)
                for text in (reminder, followup):
                    self.assertIn('14:30', text)
                    self.assertIn(self.task['title'], text)
                    self.assertNotRegex(text, '[가-힣]')
        self.assertEqual(reminder_text(self.task, self.now),
                         reminder_text(self.task, self.now, response_language='auto'))

    async def test_opener_instructions_and_failed_generation(self):
        for language, target in [('en', '영어'), ('ja', '일본어'), ('zh', '중국어')]:
            client = SimpleNamespace(send_event=AsyncMock(side_effect=RuntimeError('offline')))
            opener = ReminderOpener(client, response_language=language)
            fallback = reminder_text(self.task, self.now, response_language=language)
            self.assertEqual(await opener.generate(self.task, fallback), fallback)
            sent = client.send_event.call_args.args[0]['response']
            self.assertIn(target, sent['instructions'])
            self.assertNotIn('한국어로', sent['instructions'])
            self.assertEqual(sent['tools'], [])

    async def test_playback_pins_language_and_keeps_original_receipt_text(self):
        runtime = SimpleNamespace(now=lambda: self.now, validate=AsyncMock(return_value=True),
                                  api=SimpleNamespace(claim=AsyncMock(return_value={'delivery_id': 'd'}),
                                                      outcome=AsyncMock()), gate=Mock(return_value=None))
        runtime.text = lambda offer, **kw: ProactiveRuntime.text(runtime, offer, **kw)
        offer = SimpleNamespace(task=self.task, settings_version=4)
        spoken = []
        async def pcm(text, **kwargs):
            spoken.append(text)
            yield b'pcm'
        fixed = SimpleNamespace(with_response_language=Mock(return_value=SimpleNamespace(stream_pcm=pcm)))
        tts = SimpleNamespace(for_utterance=Mock(return_value=fixed))
        audio = Mock(get_buffered_output_duration=Mock(return_value=0))
        finished = AsyncMock()
        original = '  14:30に会議があります。準備はできましたか？  '
        draft = AsyncMock(return_value=original)
        await play_reminder(runtime, offer, tts, audio, 'study', Mock(), finished,
                            response_language='ja', make_text=draft)
        self.assertIn('明日', draft.call_args.args[1])
        fixed.with_response_language.assert_called_once_with('ja')
        self.assertNotRegex(spoken[0], '[가-힣]')
        self.assertIn('14', spoken[0])
        finished.assert_awaited_once_with(original)

    async def test_live_language_per_segment_with_stable_chunk_voice(self):
        from live_tts import LiveTTSQueue
        from test_live_tts import PlaybackAudio
        spoken = []
        async def pcm(text, **kwargs):
            spoken.append(text)
            yield b'\0\0'*240
        client = SimpleNamespace(response_language='ko', with_response_language=Mock(
            return_value=SimpleNamespace(stream_pcm=pcm)))
        audio = PlaybackAudio()
        queue = LiveTTSQueue(client, audio, max_chars=12)
        queue.start()
        try:
            raw = '明日は3時に集合です。'
            queue.feed(raw)
            queue.begin_drain()
            async with asyncio.timeout(2):
                while not queue.drained and not queue.error_code:
                    await asyncio.sleep(.01)
            self.assertIsNone(queue.error_code)
            self.assertEqual(client.with_response_language.call_count, 1)
            self.assertIn(client.with_response_language.call_args.args[0], ('ja', 'auto'))
            self.assertIn('3', ''.join(spoken))
            self.assertEqual(queue.completed_chars, len(raw))
        finally:
            await queue.close()
            await audio.stop()
