"""Read local exhibition credentials without inheriting a personal account.

This module performs no HTTP requests and never writes credentials.  Deployment
archives contain this source, not any of the local files it reads.
"""
from __future__ import annotations

import hashlib
import importlib
import io
import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote, urlsplit

import dotenv
from dotenv.parser import parse_stream


ROOT = Path(__file__).resolve().parents[1]
EXHIBITION_USER_ID = os.environ.get("MINDMATE_DEMO_USER_ID", "demo_account").strip()
if (not 1 <= len(EXHIBITION_USER_ID) <= 64 or not EXHIBITION_USER_ID.isascii()
        or not EXHIBITION_USER_ID.replace("_", "").replace("-", "").isalnum()
        or not EXHIBITION_USER_ID[0].isalnum()):
    raise ValueError("MINDMATE_DEMO_USER_ID must be a valid account ID")
DEFAULT_SERVER_URL = os.environ.get("MINDMATE_DEMO_SERVER_URL", "https://api.example.invalid").strip().rstrip("/")
SHERPA_MODEL_DIRECTORY = "sherpa-onnx-streaming-zipformer-korean-2024-06-16"

# The existing source modules use absolute imports such as ``from config``.
for _path in (ROOT, ROOT / "src"):
    _value = str(_path)
    while _value in sys.path:
        sys.path.remove(_value)
    sys.path.insert(0, _value)

# Legacy config imports load_dotenv() at module scope.  Do not let that import
# populate this product process with the host's personal-account settings.
# This happens synchronously during application startup, before worker threads.
_dotenv_loader = dotenv.load_dotenv
try:
    dotenv.load_dotenv = lambda *args, **kwargs: False
    _config_module = importlib.import_module("config")
finally:
    dotenv.load_dotenv = _dotenv_loader
_config_module.load_dotenv = _dotenv_loader

AppConfig = _config_module.AppConfig
load_assistant_profile = _config_module.load_assistant_profile

from wakeword import ZIPFORMER_174M

# kangkyu/icefall-asr-ko-streaming-zipformer-174m, revision 43f2ae25, INT8 chunk-16
WAKE_MODEL_FILES = {
    "decoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx":
        "f5dfa6c8609b29da86c739d4904889475c33b62e28e70c619952a0ee6c31416f",
    "encoder-epoch-99-avg-1-chunk-16-left-128.int8.onnx":
        "e595e2e37f46078387868ffa656b775de787fa511cf851cf8e1892d7dbdabe54",
    "joiner-epoch-99-avg-1-chunk-16-left-128.int8.onnx":
        "64efd9aeb71fb2278c713b3d5eb5ec45edf6b2ccd8716d3709044f17723c13fd",
    "tokens.txt":
        "435dfb9e0a2b6a79124f1a4d8f0f33a951b25384726e2e0d854f081533e6ec9d",
}


def verified_wake_model(directory: Path) -> bool:
    """Check the separate local weights before passing them to the native runtime."""
    try:
        for name, expected in WAKE_MODEL_FILES.items():
            with (directory / name).open("rb") as src:
                if hashlib.file_digest(src, "sha256").hexdigest() != expected:
                    return False
        return True
    except OSError:
        return False


class ProductConfigError(RuntimeError):
    """A short, credential-free message suitable for the product screen."""


class _ProductAppConfig(AppConfig):
    """Keep accidental repr/print from exposing the inherited secret fields."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "AppConfig(profile_name='pi', memory_user_id=<redacted>)"


def default_connection_path() -> Path:
    """Same per-user private location used by the existing exhibition setup."""
    local = os.environ.get("LOCALAPPDATA", "").strip()
    base = Path(local) if local else Path.home() / "AppData" / "Local"
    return base / "MindMate" / "demo-accounts" / EXHIBITION_USER_ID / "connection.json"


def _local_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else ROOT / path


def _read_text(path: Path, *, optional: bool = False) -> str:
    try:
        if optional and not path.exists():
            return ""
        if not path.is_file() or path.stat().st_size > 128 * 1024:
            raise ProductConfigError("로컬 연결 설정을 확인해 주세요.")
        return path.read_text(encoding="utf-8-sig")
    except ProductConfigError:
        raise
    except (OSError, UnicodeError, ValueError):
        raise ProductConfigError("로컬 연결 설정을 읽을 수 없습니다.") from None


def _read_env(path: Path, *, optional: bool = False) -> dict[str, str]:
    # No interpolation: a file must not borrow an unrelated account's key from
    # the process environment through ${...} substitutions.
    text = _read_text(path, optional=optional)
    values: dict[str, str] = {}
    for binding in parse_stream(io.StringIO(text)):
        if binding.error:
            raise ProductConfigError("로컬 연결 설정 형식을 확인해 주세요.")
        if binding.key is not None:
            values[binding.key] = binding.value or ""
    return values


def _value(values: dict, key: str) -> str:
    value = values.get(key, "")
    return value.strip() if isinstance(value, str) else ""


def _credential_source() -> tuple[dict, dict[str, str]]:
    explicit_env = os.environ.get("MINDMATE_APP_ENV_FILE", "").strip()
    local_env = ROOT / "mindmate_app" / ".env"
    if explicit_env or local_env.exists():
        values = _read_env(_local_path(explicit_env) if explicit_env else local_env)
        return {
            "user_id": _value(values, "MINDMATE_USER_ID"),
            "server_url": _value(values, "MINDMATE_SERVER_URL") or DEFAULT_SERVER_URL,
            "api_key": _value(values, "MINDMATE_API_KEY"),
        }, values

    explicit_json = os.environ.get("MINDMATE_APP_CONNECTION_FILE", "").strip()
    path = _local_path(explicit_json) if explicit_json else default_connection_path()
    if not path.exists():
        raise ProductConfigError("전시 계정 연결 설정이 필요합니다.")
    try:
        values = json.loads(_read_text(path))
    except (ValueError, TypeError):
        raise ProductConfigError("전시 계정 연결 설정 형식을 확인해 주세요.") from None
    if not isinstance(values, dict):
        raise ProductConfigError("전시 계정 연결 설정 형식을 확인해 주세요.")
    return values, {}


def _server_url(value: str) -> str:
    value = value or DEFAULT_SERVER_URL
    try:
        parts = urlsplit(value)
        if (parts.scheme != "https" or not parts.hostname or parts.username is not None
                or parts.password is not None or parts.query or parts.fragment
                or parts.path not in {"", "/"} or any(c.isspace() for c in value)
                or "\\" in value or parts.port not in {None, 443}):
            raise ValueError
    except (ValueError, TypeError):
        raise ProductConfigError("전시 서버 HTTPS 주소를 확인해 주세요.") from None
    return value.rstrip("/")


def _secret(value: str) -> str:
    # Reject interpolated placeholders and control characters before any client
    # receives a key.  Do not validate a provider-specific prefix here.
    if not value or "${" in value or any(not 33 <= ord(c) <= 126 for c in value):
        return ""
    return value


def load_product_config() -> AppConfig:
    """Load this device's exhibition-only configuration; no network or writes.

    Credentials: explicit MINDMATE_APP_ENV_FILE, product mindmate_app/.env,
    explicit MINDMATE_APP_CONNECTION_FILE, then the private connection.json.
    A selected but invalid source fails closed; it never falls through.
    OPENAI_API_KEY alone may additionally come from the host environment/.env.
    """
    try:
        credentials, dedicated = _credential_source()
        if _value(credentials, "user_id") != EXHIBITION_USER_ID:
            raise ProductConfigError("전시 계정으로만 연결할 수 있습니다.")
        memory_key = _secret(_value(credentials, "api_key"))
        if not memory_key:
            raise ProductConfigError("전시 계정 연결 키가 필요합니다.")
        server_url = _server_url(_value(credentials, "server_url"))

        host_value = os.environ.get("MINDMATE_HOST_ROOT", "").strip()
        host_root = _local_path(host_value) if host_value else ROOT
        openai_key = _value(dedicated, "OPENAI_API_KEY")
        if not openai_key:
            openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not openai_key:
            # Deliberately ignore every other field from the host's .env.
            openai_key = _value(_read_env(host_root / ".env", optional=True), "OPENAI_API_KEY")
        openai_key = _secret(openai_key)
        if not openai_key:
            raise ProductConfigError("이 기기의 대화 API 설정이 필요합니다.")

        profile_path = ROOT / "settings" / "assistant_profile.pi.json"
        try:
            profile = load_assistant_profile(profile_path)
        except Exception:
            raise ProductConfigError("앱 음성 설정을 확인해 주세요.") from None
        model_root = host_root / "models"
        wake_model = model_root / ZIPFORMER_174M
        if not wake_model.is_dir():
            wake_model = model_root / SHERPA_MODEL_DIRECTORY
        profile = replace(
            profile,
            language="ko",
            input_device=_value(dedicated, "MINDMATE_INPUT_DEVICE") or "default",
            output_device=_value(dedicated, "MINDMATE_OUTPUT_DEVICE") or "default",
            wake_engine="sherpa",
            wake_model_path=wake_model,
            wake_builtin_keywords=(),
            wake_keyword_paths=(),
            awake_idle_seconds=30,
            aec_enabled=False,
            barge_in_enabled=False,
        )
        return _ProductAppConfig(
            api_key=openai_key,
            model="gpt-realtime-2.1",
            reasoning_effort=_config_module.read_realtime_reasoning_effort(dedicated),
            transcribe_model="gpt-4o-mini-transcribe",
            picovoice_access_key="",
            memory_server_url=server_url,
            memory_user_id=EXHIBITION_USER_ID,
            memory_api_key=memory_key,
            memory_character_id="study",
            output_mode="cosyvoice_tts",
            tts_server_url=f"{server_url}/users/{quote(EXHIBITION_USER_ID, safe='')}/inference/tts",
            tts_timeout_seconds=120.0,
            tts_barge_in_enabled=False,
            tts_max_chars=180,
            profile_name="pi",
            profile_path=profile_path,
            profile=profile,
            tts_model="qwen-1.7b",
        )
    except ProductConfigError:
        raise
    except Exception:
        # Filesystem/parser exceptions can contain a path or a pasted key.
        raise ProductConfigError("앱 연결 설정을 확인해 주세요.") from None
