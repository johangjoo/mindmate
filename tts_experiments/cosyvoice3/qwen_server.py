"""Loopback voice backend. Model weights and speaker recordings stay on the PC."""
from __future__ import annotations

import gc
import json
import os
import threading
import time
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from tts_server import load_speaker_profiles
from reference_voice import ReferenceVoiceError, load_reference, validate_reference


MODELS = {f"qwen-{n}b": f"Qwen/Qwen3-TTS-12Hz-{n}B-Base" for n in ("0.6", "1.7")}
LANGUAGES = {"ko": "Korean", "ja": "Japanese", "en": "English", "zh": "Chinese", "auto": "Auto"}
RATE = 24000
MAX_CACHED_VOICES = 8
DEFAULT_MODEL = "qwen-1.7b"


def pcm16(wav, sr):
    import numpy as np
    wav = np.asarray(wav)
    if sr != RATE or wav.ndim != 1 or not wav.size or not np.isfinite(wav).all():
        raise ValueError("Invalid generated audio")
    return (np.clip(wav, -1, 1) * 32767).round().astype("<i2").tobytes()


class Voices:
    engine = "standard"

    def __init__(self, profiles):
        self.profiles = profiles
        self.lock = threading.Lock()
        self.model = self.key = None
        self.prompts = OrderedDict()
        self.prompt_fingerprints = {}
        self.last_used = 0.

    def unload(self):
        if self.model is not None:
            import torch
            self.prompts.clear()
            self.prompt_fingerprints.clear()
            self.model = self.key = None
            gc.collect()
            torch.cuda.empty_cache()

    def load(self, weights):
        import torch
        from qwen_tts import Qwen3TTSModel
        return Qwen3TTSModel.from_pretrained(
            weights, device_map="cuda:0", dtype=torch.bfloat16, attn_implementation="sdpa")

    def prepare(self, key, character, *, voice_reference=None):
        from huggingface_hub import snapshot_download
        # Revalidate even a cached reference: deleted or changed files are not valid.
        ref = load_reference(voice_reference) if voice_reference is not None else self.profiles[character]
        cache_key = ref.cache_key(key) if voice_reference is not None else character
        fingerprint = ref.fingerprint if voice_reference is not None else None
        if self.key != key:
            self.unload()
            weights = snapshot_download(MODELS[key], local_files_only=True)
            self.model = self.load(weights)
            self.key = key
        if cache_key in self.prompts and self.prompt_fingerprints.get(cache_key) != fingerprint:
            raise ReferenceVoiceError("voice_revision_changed")
        if cache_key not in self.prompts:
            base = self.model if self.engine == "standard" else self.model.model
            self.prompts[cache_key] = base.create_voice_clone_prompt(
                ref_audio=str(ref.prompt_audio), ref_text=ref.prompt_text, x_vector_only_mode=False)
            self.prompt_fingerprints[cache_key] = fingerprint
            while len(self.prompts) > MAX_CACHED_VOICES:
                expired, _ = self.prompts.popitem(last=False)
                self.prompt_fingerprints.pop(expired, None)
        self.prompts.move_to_end(cache_key)
        return self.prompts[cache_key]

    def synthesize(self, key, character, text, *, voice_reference=None, response_language="ko"):
        import torch
        language = LANGUAGES[response_language]
        prompt = self.prepare(key, character, voice_reference=voice_reference)
        with torch.inference_mode():
            wavs, sr = self.model.generate_voice_clone(
                text=text, language=language, voice_clone_prompt=prompt)
        return pcm16(wavs[0], sr)


class FastVoices(Voices):
    engine = "cuda-graph"

    def load(self, weights):
        from faster_qwen3_tts import FasterQwen3TTS
        return FasterQwen3TTS.from_pretrained(
            weights, device="cuda:0", dtype="bfloat16", attn_implementation="sdpa",
            backend="torch", local_files_only=True)

    def stream(self, key, character, text, *, voice_reference=None, response_language="ko"):
        language = LANGUAGES[response_language]
        prompt = self.prepare(key, character, voice_reference=voice_reference)
        chunks = self.model.generate_voice_clone_streaming(
            text=text, language=language, voice_clone_prompt=prompt, chunk_size=8)
        try:
            for wav, sr, _ in chunks:
                if len(wav):
                    yield pcm16(wav, sr)
        finally:
            chunks.close()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    secondary = None
    resident_key = None
    warmed = False

    def start_resident(self, character):
        self.resident_key = DEFAULT_MODEL
        self.default_character = character
        self.secondary = type(self.voices)(self.voices.profiles)
        # Both model sizes share the same GPU request slot, but not the weights.
        self.secondary.lock = self.voices.lock
        self.warmup()

    def warmup(self):
        state = self.voices
        args = (self.resident_key, self.default_character, "안녕하세요.")
        started = time.monotonic()
        chunks = (state.synthesize(*args),) if state.engine == "standard" else state.stream(*args)
        # Consume the full stream so the codec and CUDA graphs are ready, without playback.
        size = sum(len(chunk) for chunk in chunks)
        if not size or state.key != self.resident_key:
            raise RuntimeError("Speech warm-up did not produce audio")
        self.warmed = True
        print(f"TTS ready: {state.key} warmup={time.monotonic()-started:.2f}s", flush=True)

    def service_actions(self):
        state = self.secondary or self.voices
        if not state.lock.acquire(False):
            return
        try:
            if state.model is not None and time.monotonic() - state.last_used > 300:
                state.unload()
            if self.resident_key and not self.warmed:
                self.warmup()
        finally:
            state.lock.release()


class Handler(BaseHTTPRequestHandler):
    default_model = DEFAULT_MODEL
    model_ids = MODELS
    aliases = {}

    def reply(self, status, body, model=None, voice_reference=None, response_language="ko"):
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream" if model else "application/json")
        self.send_header("Content-Length", str(len(body)))
        if model:
            self.send_header("X-Sample-Rate", str(RATE))
            self.send_header("X-TTS-Model", model)
            self.send_header("X-TTS-Engine", model)
            self.send_header("X-Response-Language", response_language)
            self.voice_headers(voice_reference)
        self.end_headers()
        self.wfile.write(body)

    def voice_headers(self, reference):
        if reference is not None:
            self.send_header("X-Voice-ID", reference["voice_id"])
            self.send_header("X-Voice-Revision", str(reference["revision"]))

    def do_GET(self):
        if self.path != "/health":
            return self.reply(404, b"{}")
        s = self.server.voices
        ready = not self.server.resident_key or self.server.warmed
        other = self.server.secondary
        self.reply(200 if ready else 503, json.dumps(dict(
                                        status="ready" if ready else "warming", engine=s.engine,
                                        loaded_model=s.key, warmed=self.server.warmed,
                                        secondary_model=other.key if other else None, sample_rate=RATE,
                                        characters=sorted(s.profiles),
                                        busy=s.lock.locked(), response_languages=list(LANGUAGES))).encode())

    def do_POST(self):
        if self.path != "/v1/tts":
            return self.reply(404, b"{}")
        s = self.server.voices
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 16000:
                return self.reply(413, b"{}")
            data = json.loads(self.rfile.read(n))
            requested = data.get("tts_model", self.default_model)
            model = self.aliases.get(requested, requested)
            character, text = data["character_id"], data["text"]
            language = data.get("response_language", "ko")
            if language not in LANGUAGES:
                raise ValueError()
            reference = validate_reference(data["voice_reference"]) if "voice_reference" in data else None
            if model not in self.model_ids or character not in s.profiles or not isinstance(text, str) or not 0 < len(text.strip()) <= 2000:
                raise ValueError()
        except (AttributeError, KeyError, TypeError, ValueError):
            return self.reply(422, b"{}")
        if self.server.resident_key:
            if not self.server.warmed:
                return self.reply(503, b'{"error":"warming"}')
            if model != self.server.resident_key:
                s = self.server.secondary
        if not s.lock.acquire(False):
            return self.reply(503, b'{"error":"busy"}')
        started = False
        stream = None
        try:
            options = {"voice_reference": reference} if reference is not None else {}
            if language != "ko":
                options["response_language"] = language
            if s.engine == "standard":
                return self.reply(200, s.synthesize(model, character, text.strip(), **options),
                                  model, reference, language)
            stream = s.stream(model, character, text.strip(), **options)
            first = next(stream)  # A load or first-chunk failure can still return HTTP 503.
            self.protocol_version = "HTTP/1.1"
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.send_header("X-Sample-Rate", str(RATE))
            self.send_header("X-TTS-Model", requested)
            self.send_header("X-TTS-Engine", model)
            self.send_header("X-Response-Language", language)
            self.voice_headers(reference)
            started = True
            self.end_headers()
            self.write_chunk(first)
            for chunk in stream:
                self.write_chunk(chunk)
            self.wfile.write(b"0\r\n\r\n")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except ReferenceVoiceError as exc:
            if not started:
                return self.reply(exc.status, json.dumps({"error": exc.code}).encode())
            self.close_connection = True
        except Exception as exc:
            print(f"TTS synthesis failed: {type(exc).__name__}", flush=True)
            if s is self.server.voices:
                self.server.warmed = False
            s.unload()
            if not started:
                return self.reply(503, b'{"error":"synthesis unavailable"}')
            self.close_connection = True  # Truncated chunked response, not successful EOF.
        finally:
            try:
                if stream is not None:
                    stream.close()
            finally:
                s.last_used = time.monotonic()
                s.lock.release()

    def write_chunk(self, pcm):
        self.wfile.write(f"{len(pcm):X}\r\n".encode("ascii") + pcm + b"\r\n")
        self.wfile.flush()


if __name__ == "__main__":
    os.environ["HF_HUB_OFFLINE"] = "1"
    profiles, default_character = load_speaker_profiles(Path("speaker_profiles/voices.json"))
    backend = {"standard": Voices, "cuda-graph": FastVoices}[os.getenv("MINDMATE_QWEN_ENGINE", "standard")]
    with Server(("127.0.0.1", int(os.getenv("MINDMATE_QWEN_PORT", "18786"))), Handler,
                bind_and_activate=False) as server:
        server.server_bind()
        server.voices = backend(profiles)
        server.start_resident(default_character)
        server.server_activate()
        server.serve_forever()
