"""Real loopback HTTP delays, synthetic PCM only; no provider or audio device."""
import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from src import tts_client

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from live_tts import LiveTTSQueue

METRICS = {}


async def until(predicate, timeout=2):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(.005)


class TrackedResponse:
    def __init__(self, raw):
        self.raw = raw
        self.read_started = threading.Event()
        self.read_finished = threading.Event()
        self.closed = threading.Event()
        self.close_thread_ids = []
        self.close_calls = 0

    @property
    def headers(self):
        return self.raw.headers

    def read(self, size):
        self.read_started.set()
        try:
            return self.raw.read(size)
        finally:
            self.read_finished.set()

    def close(self):
        self.close_calls += 1
        self.close_thread_ids.append(threading.get_ident())
        try:
            self.raw.close()
        finally:
            self.closed.set()


class TTSCancellationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.header_gate, self.body_gate = threading.Event(), threading.Event()
        self.header_gate.set()
        self.request_arrived = threading.Event()
        self.headers_sent = threading.Event()
        self.handler_done = threading.Event()
        self.responses = []
        self.error_closes = []
        self.consumers = []
        self.payload = b'\x01\x00\x02\x00'
        self.delay = .5
        self.model = 'cosyvoice'
        self.status = 200
        fixture = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', '0')))
                fixture.request_arrived.set()
                try:
                    fixture.header_gate.wait(2)
                    self.send_response(fixture.status)
                    self.send_header('X-TTS-Model', fixture.model)
                    self.send_header('X-Sample-Rate', '24000')
                    self.send_header('Content-Length', str(len(fixture.payload)))
                    self.end_headers()
                    self.wfile.flush()
                    fixture.headers_sent.set()
                    fixture.body_gate.wait(fixture.delay)
                    self.wfile.write(fixture.payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    fixture.handler_done.set()

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=.01), daemon=True)
        self.thread.start()
        real_open = tts_client.urlopen
        def tracking_open(*args, **kwargs):
            try:
                raw = real_open(*args, **kwargs)
            except HTTPError as error:
                original_close = error.close
                def track_error_close():
                    self.error_closes.append(threading.get_ident())
                    original_close()
                error.close = track_error_close
                raise
            response = TrackedResponse(raw)
            self.responses.append(response)
            return response
        self.enterContext(patch.object(tts_client, 'urlopen', side_effect=tracking_open))
        self.client = tts_client.CosyVoiceTTSClient(
            f'http://127.0.0.1:{self.server.server_address[1]}', timeout_seconds=2)

    async def asyncTearDown(self):
        self.header_gate.set()
        self.body_gate.set()
        for task in self.consumers:
            if not task.done():
                task.cancel()
        await asyncio.gather(*self.consumers, return_exceptions=True)
        await asyncio.to_thread(self.server.shutdown)
        self.server.server_close()
        await asyncio.to_thread(self.thread.join, 2)
        if self.responses:
            await until(lambda: all(response.closed.is_set() for response in self.responses))
        await until(lambda: not tts_client._BACKGROUND_IO)

    def consume(self):
        pcm = []
        async def run():
            async for chunk in self.client.stream_pcm('synthetic text'):
                pcm.append(chunk)
        task = asyncio.create_task(run())
        self.consumers.append(task)
        return task, pcm

    async def test_cancel_delayed_read_returns_promptly_without_blocking_loop(self):
        task, pcm = self.consume()
        await until(lambda: self.responses and self.responses[0].read_started.is_set())
        ticks = []
        stop = asyncio.Event()
        async def heartbeat():
            while not stop.is_set():
                ticks.append(time.monotonic())
                await asyncio.sleep(.01)
        heartbeat_task = asyncio.create_task(heartbeat())
        try:
            await asyncio.sleep(.02)
            began = time.monotonic()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            elapsed = time.monotonic() - began
            await asyncio.sleep(.03)
        finally:
            stop.set()
            await heartbeat_task
        self.assertLess(elapsed, .2, f'cancel waited {elapsed:.3f}s for network body')
        max_gap = max(b-a for a, b in zip(ticks, ticks[1:]))
        self.assertLess(max_gap, .15)
        METRICS['cancel_read_seconds'] = round(elapsed, 6)
        METRICS['maximum_heartbeat_gap_seconds'] = round(max_gap, 6)
        self.assertEqual(pcm, [])
        self.body_gate.set()
        await until(lambda: self.responses[0].closed.is_set())
        self.assertNotIn(threading.get_ident(), self.responses[0].close_thread_ids)

    async def test_repeated_cancellation_keeps_cleanup_owned_and_closes_once(self):
        task, pcm = self.consume()
        await until(lambda: self.responses and self.responses[0].read_started.is_set())
        task.cancel()
        await asyncio.sleep(.01)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.body_gate.set()
        await until(lambda: self.responses[0].closed.is_set())
        self.assertEqual(self.responses[0].close_calls, 1)
        self.assertEqual(pcm, [])

    async def test_live_queue_close_is_prompt_with_real_delayed_http_body(self):
        class Audio:
            def __init__(self):
                self.output = []
                self.callback = None
            def set_playback_callback(self, value):
                self.callback = value
            def has_pending_playback_callback(self):
                return False
            def get_output_drain_remaining(self):
                return 0
            def get_buffered_output_duration(self):
                return 0
            def clear_output_audio(self):
                self.output.clear()
            def reset_output_tracking(self):
                pass
            def queue_output_audio(self, chunk, **kwargs):
                self.output.append(chunk)
        audio = Audio()
        queue = LiveTTSQueue(self.client, audio)
        queue.start()
        queue.feed('Synthetic sentence.')
        try:
            await until(lambda: self.responses and self.responses[0].read_started.is_set())
            began = time.monotonic()
            queue.abort()
            await queue.close()
            elapsed = time.monotonic() - began
            self.assertLess(elapsed, .2)
            METRICS['live_queue_close_seconds'] = round(elapsed, 6)
            self.body_gate.set()
            await until(lambda: self.responses[0].closed.is_set())
            self.assertEqual(audio.output, [])
            self.assertEqual(queue.completed_chars, 0)
            self.assertIsNone(audio.callback)
        finally:
            self.body_gate.set()
            await queue.close()
        self.assertEqual(self.responses[0].close_calls, 1)

    async def test_cancel_during_open_eventually_closes_late_response(self):
        self.header_gate.clear()
        task, pcm = self.consume()
        await until(self.request_arrived.is_set)
        began = time.monotonic()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertLess(time.monotonic() - began, .2)
        self.header_gate.set()
        self.body_gate.set()
        await until(lambda: self.responses and self.responses[0].closed.is_set())
        self.assertEqual(pcm, [])
        self.assertEqual(self.responses[0].close_calls, 1)
        self.assertNotIn(threading.get_ident(), self.responses[0].close_thread_ids)

    async def test_normal_stream_preserves_pcm_and_closes_once_offloop(self):
        self.body_gate.set()
        task, pcm = self.consume()
        await task
        self.assertEqual(b''.join(pcm), self.payload)
        await until(lambda: self.responses[0].closed.is_set())
        self.assertEqual(self.responses[0].close_calls, 1)
        self.assertNotIn(threading.get_ident(), self.responses[0].close_thread_ids)

    async def test_model_mismatch_still_closes_without_yielding_pcm(self):
        self.model = 'qwen-0.6b'
        self.body_gate.set()
        task, pcm = self.consume()
        with self.assertRaises(tts_client.TTSModelMismatchError):
            await task
        self.assertEqual(pcm, [])
        await until(lambda: self.responses[0].closed.is_set())
        self.assertNotIn(threading.get_ident(), self.responses[0].close_thread_ids)

    async def test_http_error_response_also_closes_offloop_with_existing_status_error(self):
        self.status = 503
        self.body_gate.set()
        task, pcm = self.consume()
        with self.assertRaisesRegex(RuntimeError, r'TTS server request failed \(HTTP 503\)'):
            await task
        await until(lambda: len(self.error_closes) == 1)
        self.assertNotIn(threading.get_ident(), self.error_closes)
        self.assertEqual(pcm, [])


class ResponseLeaseTests(unittest.TestCase):
    def test_abandoned_queued_opener_never_dispatches_http(self):
        lease = tts_client._ResponseLease()
        self.assertFalse(lease.abandon())
        with patch.object(tts_client, 'urlopen') as opener:
            with self.assertRaisesRegex(RuntimeError, 'cancelled before opening'):
                lease.open(object(), 1)
        opener.assert_not_called()


if __name__ == '__main__':
    unittest.main()
