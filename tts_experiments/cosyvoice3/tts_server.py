from __future__ import annotations

import argparse
import gc
import json
import os
import threading
import time
import traceback
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from cosyvoice_runtime import (
    DEFAULT_PROMPT_TEXT,
    MODEL_DIRECTORY_NAME,
    MODEL_ID,
    default_prompt_audio,
    load_model,
    register_speaker,
    resolve_runtime_paths,
    synthesis_chunks,
)



@dataclass(slots=True, frozen=True)
class SpeakerProfile:
    character_id: str
    speaker_id: str
    mode: str
    prompt_audio: Path
    prompt_text: str
    instruct: str = ""


class TTSState:
    def __init__(
        self,
        *,
        model: Any,
        torch: Any,
        profiles: dict[str, SpeakerProfile],
        default_character_id: str,
        model_dir: Path | None = None,
        loader=None,
    ) -> None:
        self.model = model
        self.torch = torch
        self.loader = loader
        self.last_used = 0.
        self.profiles = profiles
        self.default_character_id = default_character_id
        self.model_dir = model_dir or Path(MODEL_DIRECTORY_NAME)
        self.model_source = (
            "fine_tuned"
            if (self.model_dir / "MINDMATE_FINETUNE_INFO.json").is_file()
            else "base"
        )
        self.lock = threading.Lock()

    def resolve_profile(self, character_id: str) -> SpeakerProfile:
        return self.profiles.get(character_id) or self.profiles[self.default_character_id]

    def pcm_chunks(self, text: str, character_id: str):
        profile = self.resolve_profile(character_id)
        with self.lock:
            if self.model is None:
                self.model, self.torch = self.loader()
            try:
                yield from self._synthesize(text, profile)
            finally:
                self.last_used = time.monotonic()

    def release_idle(self):
        if self.loader is None or self.model is None or not self.lock.acquire(False):
            return
        try:
            if time.monotonic() - self.last_used > 300:
                self.model = None
                gc.collect()
                self.torch.cuda.empty_cache()
        finally:
            self.lock.release()

    def _synthesize(self, text, profile):
        for item in synthesis_chunks(
                self.model,
                mode=profile.mode,
                text=text,
                prompt_audio=profile.prompt_audio,
                prompt_text=profile.prompt_text,
                instruct=profile.instruct,
                speaker_id=profile.speaker_id,
                stream=True,
            ):
            speech = item["tts_speech"].detach().reshape(-1)
            pcm16 = (
                speech.clamp(-1.0, 1.0)
                .mul(32767.0)
                .round()
                .to(self.torch.int16)
                .cpu()
                .contiguous()
                .numpy()
                .tobytes()
            )
            if pcm16:
                yield pcm16


class TTSServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], state: TTSState) -> None:
        self.state = state
        super().__init__(address, TTSHandler)

    def service_actions(self):
        self.state.release_idle()


class TTSHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: TTSServer

    def do_GET(self) -> None:
        if self.path != "/health":
            self._send_json(404, {"error": "not found"})
            return
        self._send_json(
            200,
            {
                "status": "ready",
                "model": MODEL_ID,
                "model_source": self.server.state.model_source,
                "model_dir": self.server.state.model_dir.name,
                "sample_rate": int(getattr(self.server.state.model, "sample_rate", 24000)),
                "loaded": self.server.state.model is not None,
                "busy": self.server.state.lock.locked(),
                "default_character_id": self.server.state.default_character_id,
                "characters": sorted(self.server.state.profiles),
                "speakers": {
                    character_id: profile.speaker_id
                    for character_id, profile in self.server.state.profiles.items()
                },
            },
        )

    def do_POST(self) -> None:
        if self.path != "/v1/tts":
            self._send_json(404, {"error": "not found"})
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(content_length).decode("utf-8"))
            text = str(payload.get("text", "")).strip()
            character_id = str(payload.get("character_id", "")).strip()
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            self._send_json(400, {"error": f"invalid JSON: {exc}"})
            return

        if not text:
            self._send_json(400, {"error": "text is required"})
            return
        if len(text) > 10000:
            self._send_json(413, {"error": "text is too long"})
            return

        profile = self.server.state.resolve_profile(character_id)

        stream = None
        started = False
        self.close_connection = True
        try:
            stream = self.server.state.pcm_chunks(text, character_id)
            first = next(stream)  # No 200 response until synthesis produces PCM.
            started = True
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("X-Audio-Format", "pcm_s16le")
            self.send_header("X-Sample-Rate", str(self.server.state.model.sample_rate))
            self.send_header("X-Channels", "1")
            self.send_header("X-Character-Id", profile.character_id)
            self.send_header("X-Speaker-Id", profile.speaker_id)
            self.send_header("Connection", "close")
            self.end_headers()
            self._write_chunk(first)
            for pcm16 in stream:
                self._write_chunk(pcm16)
            # Only exhausted, successful synthesis gets a normal chunked EOF.
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception:
            traceback.print_exc()
            if not started:
                self._send_json(503, {"error": "synthesis unavailable"})
            # After headers, close without a final chunk so clients reject the
            # incomplete PCM instead of treating a cut-off reply as successful.
        finally:
            if stream is not None:
                stream.close()  # Release TTSState.lock even if the reader left.

    def _write_chunk(self, pcm16: bytes) -> None:
        self.wfile.write(f"{len(pcm16):X}\r\n".encode("ascii"))
        self.wfile.write(pcm16)
        self.wfile.write(b"\r\n")
        self.wfile.flush()

    def log_message(self, format: str, *args: object) -> None:
        try:
            print(f"[tts-server] {self.address_string()} {format % args}", flush=True)
        except BrokenPipeError:
            pass

    def _send_json(self, status: int, payload: dict[str, object]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Persistent CosyVoice PCM streaming server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--mode", choices=("zero_shot", "instruct"), default="zero_shot")
    parser.add_argument("--prompt-audio", type=Path)
    parser.add_argument("--prompt-text", default=DEFAULT_PROMPT_TEXT)
    parser.add_argument("--prompt-text-file", type=Path)
    parser.add_argument("--instruct", default="")
    parser.add_argument("--speaker-id", default="mindmate_voice")
    parser.add_argument("--profiles-file", type=Path)
    return parser.parse_args()


def load_speaker_profiles(path: Path) -> tuple[dict[str, SpeakerProfile], str]:
    config_path = path.expanduser().resolve()
    data = json.loads(config_path.read_text(encoding="utf-8"))
    raw_characters = data.get("characters")
    if not isinstance(raw_characters, dict) or not raw_characters:
        raise ValueError("Speaker profiles must contain a non-empty 'characters' object")

    profiles: dict[str, SpeakerProfile] = {}
    for character_id, raw_profile in raw_characters.items():
        if not isinstance(character_id, str) or not character_id.strip():
            raise ValueError("Each speaker profile needs a non-empty character ID")
        if not isinstance(raw_profile, dict):
            raise ValueError(f"Speaker profile {character_id!r} must be an object")

        mode = str(raw_profile.get("mode", "zero_shot")).strip()
        if mode not in {"zero_shot", "instruct"}:
            raise ValueError(f"Unsupported mode for {character_id!r}: {mode}")
        speaker_id = str(raw_profile.get("speaker_id", "")).strip()
        if not speaker_id:
            raise ValueError(f"Speaker profile {character_id!r} needs speaker_id")

        prompt_audio = _resolve_profile_path(
            config_path.parent,
            raw_profile.get("prompt_audio"),
            character_id,
            "prompt_audio",
        )
        prompt_text_file = _resolve_profile_path(
            config_path.parent,
            raw_profile.get("prompt_text_file"),
            character_id,
            "prompt_text_file",
        )
        prompt_text = prompt_text_file.read_text(encoding="utf-8").strip()
        if not prompt_text:
            raise ValueError(f"Speaker profile {character_id!r} has empty prompt text")

        profiles[character_id] = SpeakerProfile(
            character_id=character_id,
            speaker_id=speaker_id,
            mode=mode,
            prompt_audio=prompt_audio,
            prompt_text=prompt_text,
            instruct=str(raw_profile.get("instruct", "")).strip(),
        )

    default_character_id = str(data.get("default_character_id", "")).strip()
    if default_character_id not in profiles:
        raise ValueError("default_character_id must match a configured character")
    return profiles, default_character_id


def _resolve_profile_path(
    base_dir: Path,
    value: object,
    character_id: str,
    field_name: str,
) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Speaker profile {character_id!r} needs {field_name}")
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    path = path.resolve()
    if not path.exists():
        raise FileNotFoundError(f"Speaker profile file not found: {path}")
    return path


def load_registered_model(paths, profiles):
    print(f"[tts-server] loading {MODEL_ID}", flush=True)
    model, torch, _, _ = load_model(paths)
    for profile in profiles.values():
        register_speaker(
            model, mode=profile.mode, speaker_id=profile.speaker_id,
            prompt_audio=profile.prompt_audio, prompt_text=profile.prompt_text,
            instruct=profile.instruct,
        )
    return model, torch


def main() -> None:
    args = parse_args()
    paths = resolve_runtime_paths()
    if args.profiles_file:
        profiles, default_character_id = load_speaker_profiles(args.profiles_file)
    else:
        prompt_audio = (args.prompt_audio or default_prompt_audio(paths)).expanduser().resolve()
        prompt_text = args.prompt_text
        if args.prompt_text_file:
            prompt_text = args.prompt_text_file.expanduser().read_text(encoding="utf-8").strip()
        if not prompt_text:
            raise ValueError("Prompt text must not be empty")
        default_character_id = "study"
        profiles = {
            default_character_id: SpeakerProfile(
                character_id=default_character_id,
                speaker_id=args.speaker_id,
                mode=args.mode,
                prompt_audio=prompt_audio,
                prompt_text=prompt_text,
                instruct=args.instruct,
            )
        }

    lazy = os.getenv("MINDMATE_COSY_LAZY") == "1"
    def loader():
        return load_registered_model(paths, profiles)
    model, torch = (None, None) if lazy else loader()
    state = TTSState(
        model=model,
        torch=torch,
        profiles=profiles,
        default_character_id=default_character_id,
        model_dir=paths.model,
        loader=loader if lazy else None,
    )
    server = TTSServer((args.host, args.port), state)
    print(
        f"[tts-server] ready http://{args.host}:{args.port} "
        f"(lazy={lazy}, characters={','.join(profiles)})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
