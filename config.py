"""MindMate 전역 설정을 읽어 오는 모듈."""

from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:

    def load_dotenv(*args, **kwargs) -> bool:
        """python-dotenv가 없을 때도 import 실패 없이 동작하게 하는 fallback."""
        return False


def _resolve_env_path() -> Path:
    """현재 프로젝트 구조에서 가장 가까운 .env 파일 경로를 찾는다."""
    base_dir = Path(__file__).resolve().parent
    candidates = [
        base_dir / ".env",
        base_dir.parent / ".env",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[-1]


_ENV_PATH = _resolve_env_path()
load_dotenv(_ENV_PATH)

API_KEY: str = os.getenv("OPENAI_API_KEY", "").strip()
MODEL: str = os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime-mini").strip() or "gpt-realtime-mini"

WS_URL: str = f"wss://api.openai.com/v1/realtime?model={MODEL}"
AUTH_HEADER: str = f"Authorization: Bearer {API_KEY}"
BETA_HEADER: str = "OpenAI-Beta: realtime=v1"

SAMPLE_RATE: int = 24_000
CHANNELS: int = 1
AUDIO_FORMAT: str = "pcm16"
VOICE: str = os.getenv("OPENAI_VOICE", "alloy").strip() or "alloy"
DEFAULT_WEATHER_LOCATION: str = (
    os.getenv("DEFAULT_WEATHER_LOCATION", "Seoul").strip() or "Seoul"
)

RECONNECT_MAX_RETRIES: int = 3
RECONNECT_DELAY_SEC: float = 2.0

ROBOT_NAME: str = os.getenv("ROBOT_NAME", "MindMate").strip() or "MindMate"
DEFAULT_USER_ID: str = (
    os.getenv("DEFAULT_USER_ID", "user_005").strip() or "user_005"
)

# 메모리 저장소와 통신할 때 사용할 API 주소와 타임아웃이다.
MEMORY_API_BASE_URL: str = (
    os.getenv("MEMORY_API_BASE_URL", "http://127.0.0.1:8000").strip().rstrip("/")
)
MEMORY_API_TIMEOUT_SECONDS: int = int(
    os.getenv("MEMORY_API_TIMEOUT_SECONDS", "10")
)

# 구글 캘린더 연동에 필요한 파일 경로와 기본 동작 값이다.
GOOGLE_CALENDAR_CREDENTIALS_PATH: str = (
    os.getenv(
        "GOOGLE_CALENDAR_CREDENTIALS_PATH",
        str((Path(__file__).resolve().parent / "credentials.json").resolve()),
    ).strip()
)
GOOGLE_CALENDAR_TOKEN_PATH: str = (
    os.getenv(
        "GOOGLE_CALENDAR_TOKEN_PATH",
        str((Path(__file__).resolve().parent / "google_calendar_token.json").resolve()),
    ).strip()
)
GOOGLE_CALENDAR_ID: str = os.getenv("GOOGLE_CALENDAR_ID", "primary").strip() or "primary"
GOOGLE_CALENDAR_TIMEZONE: str = (
    os.getenv("GOOGLE_CALENDAR_TIMEZONE", "Asia/Seoul").strip() or "Asia/Seoul"
)
GOOGLE_CALENDAR_DEFAULT_DURATION_MINUTES: int = int(
    os.getenv("GOOGLE_CALENDAR_DEFAULT_DURATION_MINUTES", "60")
)

# 사용자 발화를 자동 저장할지 여부다.
AUTO_SAVE_USER_UTTERANCES: bool = (
    os.getenv("AUTO_SAVE_USER_UTTERANCES", "true").strip().lower()
    not in {"0", "false", "no", "off"}
)
