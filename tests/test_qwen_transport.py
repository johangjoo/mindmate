"""Exercise the real urllib HTTP response reader with a memory-only socket."""
import asyncio
from http.client import HTTPResponse, IncompleteRead
from io import BytesIO
from pathlib import Path
import sys
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import tts_client


class QwenTransportTests(unittest.IsolatedAsyncioTestCase):
    def response(self, body, framing=b'Transfer-Encoding: chunked'):
        raw = (b'HTTP/1.1 200 OK\r\nX-TTS-Model: qwen-1.7b\r\nX-Sample-Rate: 24000\r\n'
               + framing + b'\r\n\r\n' + body)
        response = HTTPResponse(SimpleNamespace(makefile=lambda mode: BytesIO(raw)))
        response.begin()
        return response

    def stream(self, response, model='qwen-1.7b'):
        self.enterContext(patch.object(tts_client, 'urlopen', return_value=response))
        client = tts_client.CosyVoiceTTSClient('https://example.invalid/tts', tts_model=model)
        return client.stream_pcm('모의 검사')

    async def test_returns_each_short_block_and_joins_split_samples(self):
        response = self.response(b'3\r\nabc\r\n3\r\ndef\r\n2\r\ngh\r\n0\r\n\r\n')
        self.assertEqual([part async for part in self.stream(response)], [b'ab', b'cdef', b'gh'])
        self.assertTrue(response.closed)

    async def test_qwen_request_checks_actual_engine_before_playback(self):
        for engine in ('qwen-1.7b', 'voxcpm2', 'qwen-0.6b', 'cosyvoice'):
            with self.subTest(engine=engine):
                response = self.response(b'2\r\nab\r\n0\r\n\r\n')
                response.headers['X-TTS-Engine'] = engine
                if engine == 'qwen-1.7b':
                    self.assertEqual([part async for part in self.stream(response)], [b'ab'])
                else:
                    with self.assertRaises(tts_client.TTSModelMismatchError):
                        await anext(self.stream(response))
                self.assertTrue(response.closed)

    async def test_legacy_qwen_selection_cannot_mask_wrong_loaded_engine(self):
        client = tts_client.CosyVoiceTTSClient('https://example.invalid/tts', tts_model='qwen-1.7b')
        for engine in ('qwen-0.6b', 'voxcpm2', 'cosyvoice'):
            with self.subTest(engine=engine), patch.object(tts_client.CosyVoiceTTSClient,
                    '_read_json', return_value={'status': 'ready', 'loaded_model': engine}):
                with self.assertRaises(tts_client.TTSModelMismatchError):
                    await client.verify()

    async def test_broken_stream_emits_received_samples_before_error(self):
        for response in (self.response(b'4\r\nabcd\r\n4\r\nef'),
                         self.response(b'6\r\nabcdef\r\n'),
                         self.response(b'abcdef', b'Content-Length: 12')):
            parts = []
            with self.assertRaises(IncompleteRead):
                async for part in self.stream(response):
                    parts.append(part)
            self.assertEqual(b''.join(parts), b'abcdef')
            self.assertTrue(response.closed)

    async def test_odd_final_byte_is_an_error_after_all_complete_samples(self):
        response = self.response(b'abcde', b'Content-Length: 5')
        stream = self.stream(response)
        self.assertEqual(await anext(stream), b'abcd')
        with self.assertRaises(ValueError):
            await anext(stream)
        self.assertTrue(response.closed)

    async def test_cancellation_closes_waiting_reader(self):
        started, release = asyncio.Event(), Event()
        loop = asyncio.get_running_loop()

        def blocking_read(size):
            loop.call_soon_threadsafe(started.set)
            release.wait(2)
            return b'ab'

        response = SimpleNamespace(headers={'X-TTS-Model':'qwen-1.7b', 'X-Sample-Rate':'24000'},
                                   read1=blocking_read, close=release.set)
        task = asyncio.create_task(anext(self.stream(response)))
        await asyncio.wait_for(started.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(release.is_set())

    async def test_cosyvoice_uses_existing_reader(self):
        response = SimpleNamespace(headers={'X-Sample-Rate':'24000'}, close=Mock(),
                                   read1=Mock(), read=Mock(side_effect=[b'xy', b'']))
        self.assertEqual([part async for part in self.stream(response, 'cosyvoice')], [b'xy'])
        response.read1.assert_not_called()
        response.close.assert_called_once()
