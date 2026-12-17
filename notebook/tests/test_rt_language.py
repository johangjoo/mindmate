"""Notebook Realtime language integration without a network, model or device."""
import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT), str(ROOT / 'tests')]

import console_session
from pc_test_app.response_language import LanguageError, LanguageSettings
from realtime_client import RealtimeClient, RealtimeClientOptions
from session_prompt import RESPONSE_LANGUAGES, build_instructions, response_language_instruction
from spoken_response import add_spoken_tts_instructions, prepare_spoken_tts_text, spoken_language
from test_farewell_session import FakeAudio, until


class Preferences:
    def __init__(self):
        self.value = ('ko', 6)
        self.writes = []
        self.reject = None

    async def read(self):
        return self.value

    async def write(self, code, expected):
        self.writes.append((code, expected))
        if self.reject:
            raise LanguageError(self.reject)
        self.value = (code, expected + 1)
        return self.value


class Socket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.sent = []

    async def send(self, raw):
        self.sent.append(json.loads(raw))

    async def close(self):
        pass

    async def __aiter__(self):
        while True:
            event = await self.incoming.get()
            try:
                yield json.dumps(event)
            finally:
                self.incoming.task_done()

    async def emit(self, kind, **data):
        await self.incoming.put(dict(type=kind, **data))
        await asyncio.wait_for(self.incoming.join(), 2)

    def events(self, kind):
        return [x for x in self.sent if x['type'] == kind]


class Speech:
    def __init__(self):
        self.languages = []
        self.utterances = []

    def with_response_language(self, language):
        self.languages.append(language)
        return self

    async def stream_pcm(self, text, **kwargs):
        self.utterances.append(text)
        yield b'\0\0'


class LanguageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.wire = Socket()
        self.store = Preferences()
        self.account = LanguageSettings(self.store)
        self.control = await self.account.begin('realtime')
        self.audio = FakeAudio()
        self.stop = asyncio.Queue()
        self.enterContext(patch('realtime_client.websockets.connect', new=AsyncMock(return_value=self.wire)))
        self.enterContext(patch('console_session.poll_console_command', return_value=None))
        self.tools = self.enterContext(patch('console_session.local_tools.execute',
                                             return_value={'action': 'end_session'}))
        self.task = None

    async def asyncTearDown(self):
        if self.task is not None and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def start(self, speech=None):
        instructions, _ = build_instructions({'text': 'memory test data'}, response_language='ko')
        if speech:
            instructions = add_spoken_tts_instructions(instructions)
        self.client = RealtimeClient(RealtimeClientOptions(
            api_key='fake', model='test', voice='test', language='ko', transcription_prompt='',
            instructions=instructions, barge_in_enabled=False, response_language='ko',
            output_modality='text' if speech else 'audio', tools=({'name': 'end_session'},)))
        self.task = asyncio.create_task(console_session.run_console_session(
            self.client, self.audio, 60, False, tts_client=speech, tts_max_chars=16,
            response_language=self.control, session_control=self.stop))
        await until(lambda: self.wire.sent)

    async def user(self, text='다음부터 일본어로 답해줘'):
        await self.wire.emit('conversation.item.input_audio_transcription.completed', transcript=text)

    async def begin(self, rid='call'):
        await self.wire.emit('response.created', response={'id': rid})

    async def done(self, rid, output, status='completed'):
        await self.wire.emit('response.done', response={'id': rid, 'output': output, 'status': status})

    async def call(self, scope='persistent', code='ja', *, status='completed', raw=None):
        if not self.wire.events('response.create'):
            await self.user()
        await self.begin()
        arg = json.dumps({'language': code, 'scope': scope}) if raw is None else raw
        item = dict(type='function_call', name='set_response_language', arguments=arg, call_id='lang1')
        await self.done('call', [item], status)

    async def ack(self, session=None):
        await self.wire.emit('session.updated', session=session or self.wire.sent[-1]['session'])

    def receipt(self):
        return json.loads(self.wire.events('conversation.item.create')[-1]['item']['output'])

    async def test_schema_transcription_and_output_mode(self):
        await self.start()
        payload = self.wire.sent[0]['session']
        self.assertNotIn('language', payload['audio']['input']['transcription'])
        self.assertFalse(payload['audio']['input']['turn_detection']['create_response'])
        self.assertEqual(payload['output_modalities'], ['audio'])
        self.assertEqual(payload['reasoning'], {'effort': 'medium'})
        self.assertEqual([item['name'] for item in payload['tools']], ['end_session', 'set_response_language'])
        schema = payload['tools'][-1]['parameters']
        self.assertEqual(set(schema['required']), {'language', 'scope'})
        self.assertFalse(schema['additionalProperties'])
        self.assertEqual(set(schema['properties']['language']['enum']), set(RESPONSE_LANGUAGES))

    async def test_persistent_waits_for_exact_ack_and_retains_memory(self):
        await self.start()
        await self.user()
        await self.call()
        self.assertEqual(self.store.writes, [('ja', 6)])
        self.assertEqual(self.control.language, 'ko')
        update = self.wire.sent[-1]
        self.assertEqual(update['type'], 'session.update')
        self.assertEqual(set(update['session']), {'type', 'instructions'})
        self.assertIn('memory test data', update['session']['instructions'])
        self.assertIn('[답변 언어 ja]', update['session']['instructions'])
        self.assertNotIn('[답변 언어 ko]', update['session']['instructions'])
        await self.ack(self.wire.sent[0]['session'])
        await self.ack({'instructions': '[답변 언어 ja]'})
        self.assertEqual(len(self.wire.events('response.create')), 1)
        self.assertFalse(self.wire.events('conversation.item.create'))
        await self.ack()
        self.assertEqual(self.control.language, 'ja')
        self.assertEqual(self.receipt(), {'ok': True, 'scope': 'persistent', 'language': 'ja'})
        self.assertEqual([e['type'] for e in self.wire.sent[-2:]],
                         ['conversation.item.create', 'response.create'])
        self.tools.assert_not_called()

    async def test_session_override_does_not_write(self):
        await self.start()
        await self.call('session', 'en')
        await self.ack()
        self.assertEqual(self.control.language, 'en')
        self.assertFalse(self.store.writes)
        self.assertEqual((await self.account.begin('realtime')).language, 'ko')

    async def test_next_session_persists_without_changing_current(self):
        await self.start()
        await self.call('next_session', 'zh')
        await self.account.refresh()
        self.assertEqual(self.store.writes, [('zh', 6)])
        self.assertEqual(len(self.wire.events('session.update')), 1)
        self.assertEqual(self.control.language, 'ko')
        self.assertEqual(self.control.desired, 'ko')
        self.assertEqual((await self.account.begin('realtime')).language, 'zh')
        self.assertTrue(self.receipt()['ok'])

    async def test_conflict_never_retries_or_confirms(self):
        self.store.reject = 'conflict'
        await self.start()
        await self.call()
        self.assertEqual(self.store.writes, [('ja', 6)])
        self.assertFalse(self.receipt()['ok'])
        self.assertEqual(self.receipt()['error'], 'conflict')
        self.assertEqual(len(self.wire.events('session.update')), 1)
        self.store.reject = None
        await self.begin('retry')
        await self.done('retry', [dict(type='function_call', name='set_response_language',
                                       arguments='{"language":"ja","scope":"persistent"}', call_id='retry')])
        self.assertEqual(self.store.writes, [('ja', 6)])
        self.assertEqual(self.receipt()['error'], 'new_user_request_required')

    async def test_no_stale_tool_success_after_remote_change(self):
        await self.start()
        await self.call()
        self.store.value = ('en', 8)
        await self.account.refresh()
        await self.ack()
        self.assertEqual(self.receipt()['error'], 'conflict')
        self.assertIn('[답변 언어 en]', self.wire.sent[-1]['session']['instructions'])
        self.assertEqual(len(self.wire.events('response.create')), 1)
        await self.ack()
        self.assertEqual(self.control.language, 'en')
        self.assertEqual(len(self.wire.events('response.create')), 2)

    async def test_invalid_cancelled_or_duplicated_arguments_do_not_save(self):
        sync = console_session._LanguageSync(None, self.control)
        for i, args in enumerate(['{}', 'invalid', '[]', 'null',
                '{"language":"ja","scope":"session","scope":"persistent"}',
                '{"language":"ja","scope":"persistent","other":true}',
                '{"language":true,"scope":"persistent"}',
                '{"language":"fr","scope":"persistent"}',
                '{"language":"ja","scope":"single"}']):
            sync.user_turn()
            result = await sync.tool({'call_id': str(i), 'arguments': args}, valid_response=True)
            self.assertFalse(result['ok'])
            self.assertEqual(result['error'], 'invalid')
        await self.start()
        await self.call(status='cancelled')
        self.assertFalse(self.store.writes)

    async def test_missing_ack_closes_without_followup_or_false_success(self):
        self.enterContext(patch('console_session._LANGUAGE_TIMEOUT', .03))
        await self.start()
        await self.call()
        reason, *_ = await asyncio.wait_for(self.task, 2)
        self.assertEqual(reason, 'error')
        self.assertFalse(self.wire.events('conversation.item.create'))
        self.assertEqual(len(self.wire.events('response.create')), 1)
        self.assertEqual(self.control.language, 'ko')

    async def test_correlated_update_error_fails_closed(self):
        await self.start()
        await self.call()
        await self.wire.emit('error', error={'event_id': self.wire.sent[-1]['event_id']})
        self.assertEqual((await asyncio.wait_for(self.task, 2))[0], 'error')
        self.assertEqual(len(self.wire.events('response.create')), 1)

    async def test_external_change_during_answer_applies_at_next_boundary(self):
        speech = Speech()
        await self.start(speech)
        await self.user('지금은 몇 시야?')
        await self.begin('r1')
        self.store.value = ('en', 7)
        await self.account.refresh()
        await asyncio.sleep(.13)
        self.assertEqual(len(self.wire.events('session.update')), 1)
        text = '2026년입니다. 지금은 3시 30분입니다.'
        await self.wire.emit('response.output_text.done', response_id='r1', text=text)
        await self.done('r1', [])
        await until(lambda: self.audio.buffered)
        self.assertEqual(speech.languages, ['ko'])
        self.assertGreater(len(speech.utterances), 1)
        self.audio.buffered = 0
        await self.user('다음은?')
        self.assertEqual(self.wire.sent[-1]['type'], 'session.update')
        self.assertIn('[답변 언어 en]', self.wire.sent[-1]['session']['instructions'])
        self.assertIn('외부 TTS', self.wire.sent[-1]['session']['instructions'])
        await self.ack()
        self.assertEqual(self.wire.sent[-1]['type'], 'response.create')
        await self.stop.put('sleep')
        _, turns, *_ = await asyncio.wait_for(self.task, 2)
        self.assertIn({'role': 'assistant', 'text': text}, turns)

    async def test_second_device_change_while_ack_pending(self):
        await self.start()
        self.control.select('en')
        await self.user('안녕하세요')
        self.control.select('zh')
        await self.ack()
        self.assertEqual(self.wire.sent[-1]['type'], 'session.update')
        self.assertIn('[답변 언어 zh]', self.wire.sent[-1]['session']['instructions'])
        self.assertFalse(self.wire.events('response.create'))
        await self.ack()
        self.assertEqual(self.control.language, 'zh')
        self.assertEqual(len(self.wire.events('response.create')), 1)

    async def test_translation_uses_one_utterance_language_only(self):
        speech = Speech()
        await self.start(speech)
        await self.user('일본어로 번역해 줘')
        await self.begin('r1')
        await self.wire.emit('response.output_text.done', response_id='r1', text='3時です。')
        await self.done('r1', [])
        await until(lambda: speech.utterances)
        self.assertEqual(speech.utterances, ['3時です。'])
        self.assertEqual(speech.languages, ['ja'])
        self.assertEqual(self.control.language, 'ko')
        self.assertFalse(self.store.writes)

    async def test_farewell_keeps_selected_language_until_drain(self):
        speech = Speech()
        await self.start(speech)
        await self.call('session', 'ja')
        await self.ack()
        await self.begin('end')
        await self.done('end', [dict(type='function_call', name='end_session',
                                     arguments='{}', call_id='end')])
        await self.begin('bye')
        await self.wire.emit('response.output_text.done', response_id='bye', text='おやすみ。')
        await self.done('bye', [])
        await until(lambda: self.audio.buffered)
        self.assertEqual(speech.languages, ['ja'])
        self.audio.buffered = 0
        _, turns, *_ = await asyncio.wait_for(self.task, 2)
        self.assertEqual(turns[-1]['text'], 'おやすみ。')

    def test_spoken_language_and_number_normalization(self):
        for text, preference, expected in [
                ('Five 5', 'ko', 'en'), ('3분', 'zh', 'ko'), ('时间3点', 'ko', 'auto'),
                ('おはよう', 'en', 'ja'), ('天气', 'zh', 'zh'), ('日本語', 'ja', 'ja'),
                ('hello', 'auto', 'auto')]:
            self.assertEqual(spoken_language(text, preference), expected)
        for code in ('en', 'ja', 'zh', 'auto'):
            self.assertEqual(prepare_spoken_tts_text('3.5 / 12:00', code), '3.5 / 12:00')

    def test_live_and_fallback_instructions_do_not_enable_unavailable_tool(self):
        for code in RESPONSE_LANGUAGES:
            text, _ = build_instructions(None, response_language=code, language_tool=False)
            self.assertTrue(text.startswith(response_language_instruction(code, language_tool=False)))
            self.assertNotIn('set_response_language', text)
            self.assertNotIn('항상 한국어', text)

    def test_legacy_profile_language_only_is_adapted(self):
        original = 'Speak in Korean. 한국어로 간결하게 대화합니다.'
        text, _ = build_instructions({'text': original}, fallback_instructions=original,
                                     response_language='en')
        self.assertIn('Speak in the selected response language.', text)
        self.assertEqual(text.count(original), 1)
        self.assertFalse(console_session.should_ignore_transcript('일본어로 인사해'))
