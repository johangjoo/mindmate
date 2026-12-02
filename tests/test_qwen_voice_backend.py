import http.client
import json
from pathlib import Path
import sys
import threading
import time
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tts_experiments/cosyvoice3"))
from qwen_server import FastVoices, Handler, Server, Voices
from reference_voice import ReferenceVoice, ReferenceVoiceError


class QuietHandler(Handler):
    def log_message(self, *args):
        pass


class QwenBackendTests(unittest.TestCase):
    def setUp(self):
        self.state = Voices({"study": object(), "cooking": object()})
        self.state.synthesize = Mock(return_value=b"\x01\x00" * 8)
        self.server = Server(("127.0.0.1", 0), QuietHandler)
        self.server.voices = self.state
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02})
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.shutdown)

    def post(self, **values):
        data = dict(tts_model="qwen-1.7b", character_id="cooking", text=" speech ")
        c = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        try:
            c.request("POST", "/v1/tts", json.dumps(dict(data, **values)))
            r = c.getresponse()
            return r.status, r.headers, r.read()
        finally:
            c.close()

    def test_selected_character_model_and_wire_format(self):
        status, h, pcm = self.post()
        self.assertEqual((status, h["X-TTS-Model"], h["X-Sample-Rate"], pcm),
                         (200, "qwen-1.7b", "24000", b"\x01\x00" * 8))
        self.state.synthesize.assert_called_once_with("qwen-1.7b", "cooking", "speech")

    def test_invalid_and_busy_do_not_synthesize(self):
        for data in ({"tts_model": []}, {"tts_model": "cosyvoice"}, {"character_id": "unknown"}, {"text": " "}):
            self.assertEqual(self.post(**data)[0], 422)
        with self.state.lock:
            self.assertEqual(self.post()[0], 503)
        self.state.synthesize.assert_not_called()
        self.assertEqual(self.post()[0], 200)

    def test_custom_reference_identity_is_forwarded_and_confirmed(self):
        reference = dict(owner_key="a" * 64, voice_id="b" * 32, revision=2)
        status, headers, pcm = self.post(voice_reference=reference)
        self.assertEqual((status, headers["X-Voice-ID"], headers["X-Voice-Revision"]), (200, "b" * 32, "2"))
        self.assertTrue(pcm)
        self.state.synthesize.assert_called_once_with("qwen-1.7b", "cooking", "speech", voice_reference=reference)

    def test_invalid_reference_never_uses_builtin_voice(self):
        reference = dict(owner_key="a" * 64, voice_id="b" * 32, revision=1)
        for value in (None, [], {}, dict(reference, owner_key="../other"),
                      dict(reference, revision=True), dict(reference, revision=0),
                      dict(reference, audio_path="other.wav")):
            self.assertEqual(self.post(voice_reference=value)[0], 422)
        self.state.synthesize.assert_not_called()

    def test_reference_error_preserves_model_and_releases_lock_without_fallback(self):
        reference = dict(owner_key="a" * 64, voice_id="b" * 32, revision=1)
        self.state.unload = Mock()
        for code in (404, 422):
            self.state.synthesize.side_effect = ReferenceVoiceError("unavailable", code)
            status, headers, _ = self.post(voice_reference=reference)
            self.assertEqual(status, code)
            self.assertNotIn("X-TTS-Model", headers)
            # The response may arrive before the server thread runs finally.
            # Require release within a bound instead of racing that cleanup.
            self.assertTrue(self.state.lock.acquire(timeout=1))
            self.state.lock.release()
        self.assertEqual(self.state.synthesize.call_count, 2)
        self.state.unload.assert_not_called()
        self.state.synthesize.side_effect = None
        self.assertEqual(self.post()[0], 200)

    def test_streaming_custom_reference_preserves_chunking_and_identity(self):
        reference = dict(owner_key="a" * 64, voice_id="b" * 32, revision=1)
        self.use_stream(lambda *args, **kwargs: (chunk for chunk in (b"\x01\x00", b"\x02\x00")))
        status, headers, pcm = self.post(voice_reference=reference)
        self.assertEqual((status, pcm, headers["Transfer-Encoding"]), (200, b"\x01\x00\x02\x00", "chunked"))
        self.assertEqual(headers["X-Voice-ID"], reference["voice_id"])
        self.assertEqual(headers["X-Voice-Revision"], "1")
        self.state.stream.assert_called_once_with("qwen-1.7b", "cooking", "speech", voice_reference=reference)

    def test_failure_does_not_fall_back_or_keep_lock(self):
        self.state.synthesize.side_effect = RuntimeError("test failure")
        status, h, _ = self.post()
        self.assertEqual(status, 503)
        self.assertNotIn("X-TTS-Model", h)
        self.state.synthesize.side_effect = None
        self.assertEqual(self.post(tts_model="qwen-0.6b")[0], 200)

    def test_idle_eviction_does_not_unload_during_synthesis(self):
        self.state.unload = Mock()
        with self.state.lock:
            self.state.model = object()
            self.state.last_used = time.monotonic() - 301
            self.server.service_actions()
            self.state.unload.assert_not_called()
        self.server.service_actions()
        self.state.unload.assert_called()

    def use_stream(self, factory):
        self.state = FastVoices({"study": object(), "cooking": object()})
        self.state.stream = Mock(side_effect=factory)
        self.server.voices = self.state

    def test_first_chunk_arrives_while_next_chunk_is_blocked(self):
        resume = threading.Event()
        def chunks(*args):
            yield b"\x01\x00" * 8
            if not resume.wait(3):
                raise RuntimeError("timed out waiting for reader")
            yield b"\x02\x00" * 8
        self.use_stream(chunks)
        c = http.client.HTTPConnection(*self.server.server_address, timeout=3)
        try:
            c.request("POST", "/v1/tts", json.dumps(dict(tts_model="qwen-1.7b", character_id="study", text="test")))
            r = c.getresponse()
            self.assertTrue(r.chunked)
            self.assertEqual(r.headers["X-Sample-Rate"], "24000")
            self.assertEqual(r.headers["X-TTS-Model"], "qwen-1.7b")
            self.assertEqual(r.read1(), b"\x01\x00" * 8)
            self.assertEqual(self.post()[0], 503)
            resume.set()
            self.assertEqual(r.read(), b"\x02\x00" * 8)
        finally:
            resume.set()
            c.close()

    def test_early_failure_returns_503_midstream_failure_truncates_then_recovers(self):
        def chunks(*args):
            yield b"\x01\x00" * 8
            raise RuntimeError("fixture")
        self.use_stream(lambda *a: (b for b in ()))
        self.assertEqual(self.post()[0], 503)
        self.state.stream.side_effect = chunks
        with self.assertRaises(http.client.IncompleteRead):
            self.post()
        self.state.stream.side_effect = lambda *a: (b for b in (b"\x01\x00",))
        self.assertEqual(self.post()[0], 200)

    def test_disconnected_reader_closes_generator_without_loading_again(self):
        closed = threading.Event()
        def chunks(*args):
            try:
                yield b"\x01\x00"
                self.fail("must not generate more audio after write failure")
            finally:
                closed.set()
        self.use_stream(chunks)
        self.state.unload = Mock()
        with patch.object(QuietHandler, "write_chunk", side_effect=BrokenPipeError):
            with self.assertRaises(http.client.IncompleteRead):
                self.post()
        self.assertTrue(closed.wait(1))
        self.state.unload.assert_not_called()
        self.state.stream.side_effect = lambda *a: (x for x in (b"\x02\x00",))
        self.assertEqual(self.post()[0], 200)


class VoicePromptTests(unittest.TestCase):
    def test_user_cache_is_bounded_and_owner_revision_specific_and_revalidates(self):
        state = Voices({"study": object()})
        state.key = "qwen-1.7b"
        state.model = Mock()
        state.model.create_voice_clone_prompt.side_effect = lambda **kw: kw["ref_text"]
        def reference(value):
            return ReferenceVoice(value["owner_key"], value["voice_id"], value["revision"],
                                  Path("fixture.wav"), str(value), str(value))
        base = dict(owner_key="a" * 64, voice_id="b" * 32, revision=1)
        with patch.dict(sys.modules, huggingface_hub=SimpleNamespace(snapshot_download=Mock())), \
                patch("qwen_server.load_reference", side_effect=reference) as loader:
            for value in (base, base, dict(base, owner_key="c" * 64), dict(base, revision=2)):
                state.prepare(state.key, "study", voice_reference=value)
            self.assertEqual(state.model.create_voice_clone_prompt.call_count, 3)
            self.assertEqual(loader.call_count, 4)
            for i in range(9):
                state.prepare(state.key, "study", voice_reference=dict(base, voice_id=f"{i:032x}"))
            self.assertEqual(len(state.prompts), 8)
            self.assertEqual(len(state.prompt_fingerprints), 8)
            last = dict(base, voice_id=f"{8:032x}")
            loader.side_effect = ReferenceVoiceError("voice_reference_not_found", 404)
            with self.assertRaises(ReferenceVoiceError):
                state.prepare(state.key, "study", voice_reference=last)
            loader.side_effect = lambda v: ReferenceVoice(v["owner_key"], v["voice_id"], v["revision"], Path("fixture.wav"), "changed", "changed")
            with self.assertRaisesRegex(ReferenceVoiceError, "voice_revision_changed"):
                state.prepare(state.key, "study", voice_reference=last)
        self.assertEqual(state.model.create_voice_clone_prompt.call_count, 12)

    def test_prompt_cache_is_scoped_to_speaker_and_checkpoint(self):
        profiles = {name: SimpleNamespace(prompt_audio=Path(name + ".wav"), prompt_text=name)
                    for name in ("study", "cooking")}
        state = Voices(profiles)
        checkpoints = [Mock(), Mock()]
        for m in checkpoints:
            m.create_voice_clone_prompt.side_effect = lambda **kw: kw["ref_text"]
            m.generate_voice_clone.return_value = ([[0., .1, -.1]], 24000)
        load = Mock(side_effect=checkpoints)
        torch = Mock()
        torch.inference_mode = nullcontext
        hub = SimpleNamespace(snapshot_download=Mock(side_effect=lambda model, **_: model))
        api = SimpleNamespace(Qwen3TTSModel=SimpleNamespace(from_pretrained=load))
        with patch.dict(sys.modules, torch=torch, huggingface_hub=hub, qwen_tts=api):
            for model, speaker in (("qwen-0.6b", "study"), ("qwen-0.6b", "cooking"),
                                   ("qwen-0.6b", "study"), ("qwen-1.7b", "study")):
                self.assertEqual(len(state.synthesize(model, speaker, "test")), 6)
        self.assertEqual(load.call_count, 2)
        self.assertEqual([m.create_voice_clone_prompt.call_count for m in checkpoints], [2, 1])
        self.assertEqual([c.kwargs["voice_clone_prompt"]
                          for c in checkpoints[0].generate_voice_clone.call_args_list],
                         ["study", "cooking", "study"])
        checkpoints[1].create_voice_clone_prompt.assert_called_once_with(
            ref_audio="study.wav", ref_text="study", x_vector_only_mode=False)
        self.assertEqual(set(state.prompts), {"study"})
