"""Local VoxCPM2 worker. The existing voice library and 24 kHz wire format are unchanged."""
from __future__ import annotations

import gc
import os
from collections import OrderedDict
from pathlib import Path
import threading

from qwen_server import Handler, Server, RATE, MAX_CACHED_VOICES, pcm16
from reference_voice import ReferenceVoiceError, load_reference
from tts_server import load_speaker_profiles


MODEL = "voxcpm2"
NATIVE_RATE = 48000


def pcm_stream(chunks, resampler=None):
    """Keep one filter state per utterance, flushing even a sub-block ending."""
    import numpy as np
    if resampler is None:
        import soxr
        resampler = soxr.ResampleStream(NATIVE_RATE, RATE, 1, dtype="float32")
    for chunk in chunks:
        samples = np.asarray(chunk, dtype=np.float32)
        if samples.ndim != 1 or not np.isfinite(samples).all():
            raise ValueError("Invalid VoxCPM2 samples")
        if samples.size:
            output = resampler.resample_chunk(samples, last=False)
            if output.size:
                yield pcm16(output, RATE)
    tail = resampler.resample_chunk(np.empty(0, dtype=np.float32), last=True)
    if tail.size:
        yield pcm16(tail, RATE)


class VoxVoices:
    engine = MODEL

    def __init__(self, profiles, directory):
        self.profiles = profiles
        self.directory = directory
        self.lock = threading.Lock()
        self.model = self.key = None
        self.prompts = OrderedDict()

    def load(self):
        from voxcpm import VoxCPM
        pipeline = VoxCPM.from_pretrained(
            str(self.directory), local_files_only=True, load_denoiser=False,
            optimize=os.getenv("MINDMATE_VOXCPM_COMPILE", "0") == "1", device="cuda",
        )
        if pipeline.tts_model.sample_rate != NATIVE_RATE:
            raise RuntimeError("Expected a 48 kHz VoxCPM2 checkpoint")
        self.model = pipeline.tts_model
        self.key = MODEL

    def unload(self):
        self.prompts.clear()
        self.model = self.key = None
        gc.collect()
        import torch
        torch.cuda.empty_cache()

    def prepare(self, character, reference):
        # Always check owner, revision, deletion and audio hash before a cache hit.
        if reference is None:
            ref = self.profiles[character]
            cache_key, fingerprint = ("stock", character), None
        else:
            ref = load_reference(reference)
            cache_key, fingerprint = ref.cache_key(MODEL), ref.fingerprint
        if self.model is None:
            self.load()
        if cache_key in self.prompts:
            saved_hash, prompt = self.prompts[cache_key]
            if saved_hash != fingerprint:
                raise ReferenceVoiceError("voice_revision_changed")
            self.prompts.move_to_end(cache_key)
            return prompt
        path = str(ref.prompt_audio)
        prompt = self.model.build_prompt_cache(
            prompt_text=ref.prompt_text, prompt_wav_path=path, reference_wav_path=path,
        )
        self.prompts[cache_key] = (fingerprint, prompt)
        if len(self.prompts) > MAX_CACHED_VOICES:
            self.prompts.popitem(last=False)
        return prompt

    def stream(self, key, character, text, *, voice_reference=None, response_language="ko"):
        if key != MODEL:
            raise ValueError("Unknown synthesis engine")
        # Language comes from the target text. Never read language tags aloud.
        import torch
        with torch.inference_mode():
            prompt = self.prepare(character, voice_reference)
            output = self.model.generate_with_prompt_cache_streaming(
                target_text=" ".join(text.split()), prompt_cache=prompt, retry_badcase=False,
            )
            try:
                yield from pcm_stream(wave.squeeze(0).cpu().numpy() for wave, _, _ in output)
            finally:
                output.close()


class VoxHandler(Handler):
    default_model = MODEL
    model_ids = {MODEL}
    # Older clients pin the wire ID in saved voice metadata. No Qwen weights load.
    aliases = {"qwen-1.7b": MODEL, "qwen-0.6b": MODEL}


class VoxServer(Server):
    resident_key = MODEL

    def service_actions(self):
        # One resident model. Rebuild it only after a failed synthesis.
        if self.warmed or not self.voices.lock.acquire(False):
            return
        try:
            self.warmup()
        finally:
            self.voices.lock.release()


def main():
    os.environ["HF_HUB_OFFLINE"] = "1"
    directory = Path(os.environ["MINDMATE_VOXCPM_DIR"])
    profiles, default = load_speaker_profiles(Path("speaker_profiles/voices.json"))
    with VoxServer(("127.0.0.1", int(os.getenv("MINDMATE_VOXCPM_PORT", "18786"))),
                   VoxHandler, bind_and_activate=False) as server:
        server.server_bind()
        server.voices = VoxVoices(profiles, directory)
        server.default_character = default
        server.warmup()
        server.server_activate()
        server.serve_forever()


if __name__ == "__main__":
    main()
