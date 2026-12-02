"""Real loopback HTTP framing with synthetic PCM; no models or devices."""
import http.client
import json
from pathlib import Path
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tts_experiments/cosyvoice3"))
from tts_server import SpeakerProfile, TTSHandler, TTSServer, TTSState


class FakeSpeech:
    def __init__(self, pcm):
        self.pcm = pcm

    def __getattr__(self, name):
        if name == "tobytes":
            return lambda: self.pcm
        if name in {"detach", "reshape", "clamp", "mul", "round", "to", "cpu", "contiguous", "numpy"}:
            return lambda *args: self
        raise AttributeError(name)


class CosyVoiceStreamCompletionTests(unittest.TestCase):
    def setUp(self):
        profile = SpeakerProfile("study", "fixture", "zero_shot", Path("unused.wav"), "fixture")
        self.state = TTSState(model=SimpleNamespace(sample_rate=24000),
                              torch=SimpleNamespace(int16="int16"),
                              profiles={"study": profile}, default_character_id="study")
        self.server = TTSServer(("127.0.0.1", 0), self.state)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01})
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)
        logs = patch.object(TTSHandler, "log_message")
        logs.start()
        self.addCleanup(logs.stop)
        errors = patch("tts_server.traceback.print_exc")
        errors.start()
        self.addCleanup(errors.stop)

    def response(self):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        self.addCleanup(connection.close)
        connection.request("POST", "/v1/tts", json.dumps({"text": "fixture", "character_id": "study"}))
        return connection.getresponse()

    @staticmethod
    def healthy(*args, **kwargs):
        yield {"tts_speech": FakeSpeech(b"\x11\x00" * 8)}
        yield {"tts_speech": FakeSpeech(b"\x7f\x3f")}

    def assert_recovered(self):
        self.assertFalse(self.state.lock.locked())
        with patch("tts_server.synthesis_chunks", self.healthy):
            response = self.response()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b"\x11\x00" * 8 + b"\x7f\x3f")
        self.assertFalse(self.state.lock.locked())

    def test_pre_first_chunk_failure_is_503_then_recovers(self):
        def broken(*args, **kwargs):
            raise RuntimeError("fixture detail must not reach client")
            yield
        with patch("tts_server.synthesis_chunks", broken):
            response = self.response()
            self.assertEqual(response.status, 503)
            self.assertNotIn("Transfer-Encoding", response.headers)
            self.assertEqual(json.loads(response.read()), {"error": "synthesis unavailable"})
        self.assert_recovered()

    def test_empty_synthesis_is_503_then_recovers(self):
        with patch("tts_server.synthesis_chunks", lambda *a, **k: iter(())):
            response = self.response()
            self.assertEqual(response.status, 503)
            response.read()
        self.assert_recovered()

    def test_midstream_failure_is_incomplete_not_successful_eof(self):
        def broken(*args, **kwargs):
            yield {"tts_speech": FakeSpeech(b"\x11\x00" * 8)}
            raise RuntimeError("fixture")
        with patch("tts_server.synthesis_chunks", broken):
            response = self.response()
            self.assertEqual(response.status, 200)
            self.assertTrue(response.chunked)
            with self.assertRaises(http.client.IncompleteRead) as error:
                response.read()
            self.assertEqual(error.exception.partial, b"\x11\x00" * 8)
        self.assert_recovered()

    def test_first_chunk_is_progressive_and_final_short_chunk_is_preserved(self):
        resume = threading.Event()
        self.addCleanup(resume.set)
        def progressive(*args, **kwargs):
            yield {"tts_speech": FakeSpeech(b"\x11\x00" * 8)}
            if not resume.wait(2):
                raise RuntimeError("fixture reader stalled")
            yield {"tts_speech": FakeSpeech(b"\x7f\x3f")}
        with patch("tts_server.synthesis_chunks", progressive):
            response = self.response()
            self.assertEqual(response.status, 200)
            self.assertEqual(response.headers["X-Sample-Rate"], "24000")
            self.assertEqual(response.headers["X-Character-Id"], "study")
            self.assertEqual(response.headers["X-Speaker-Id"], "fixture")
            self.assertEqual(response.read1(), b"\x11\x00" * 8)
            self.assertTrue(self.state.lock.locked())
            resume.set()
            self.assertEqual(response.read(), b"\x7f\x3f")
        self.assert_recovered()

    def test_disconnected_writer_closes_synthesis_and_releases_lock(self):
        closed = threading.Event()
        def chunks(*args, **kwargs):
            try:
                yield {"tts_speech": FakeSpeech(b"\x11\x00" * 8)}
                self.fail("generation must not continue after a broken connection")
            finally:
                closed.set()
        with patch("tts_server.synthesis_chunks", chunks), patch.object(TTSHandler, "_write_chunk", side_effect=BrokenPipeError):
            response = self.response()
            with self.assertRaises(http.client.IncompleteRead):
                response.read()
            self.assertTrue(closed.wait(1))
        self.assert_recovered()


if __name__ == "__main__":
    unittest.main()
