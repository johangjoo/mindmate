"""MindMate 전역 설정을 읽어 오는 모듈.

이 파일은 앱 전체에서 같이 쓰는 값을 한곳에서 정리한다.
메모리 서버는 사용자별 API key를 `X-API-Key` 헤더로 받아야 하므로,
서버 주소, 현재 사용자 ID, API key를 여기에서 항상 준비해 둔다.
"""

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


def _load_plain_env(path: Path) -> None:
    """python-dotenv가 없을 때 .env 파일을 직접 읽는다.

    이 함수는 `KEY=VALUE` 형태의 단순한 줄만 처리한다.
    이미 운영체제 환경 변수로 들어온 값은 덮어쓰지 않는다.
    이렇게 하면 배포 환경에서 따로 넣은 비밀값이 .env보다 우선한다.
    """
    if not path.exists():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_ENV_PATH = _resolve_env_path()
if not load_dotenv(_ENV_PATH):
    _load_plain_env(_ENV_PATH)


def _env_value(*names: str, default: str = "") -> str:
    """여러 환경 변수 이름 중 먼저 채워진 값을 가져온다.

    예를 들어 서버 주소는 새 이름인 `MINDMATE_SERVER_URL`을 우선 사용하고,
    예전 이름인 `MEMORY_API_BASE_URL`도 같이 지원한다.
    이렇게 해 두면 기존 설정 파일을 조금 늦게 바꿔도 앱이 바로 깨지지 않는다.
    """
    for name in names:
        value = os.getenv(name, "").strip()
        if value:
            return value
    return default


def _env_bool(name: str, default: bool) -> bool:
    """문자열 환경 변수를 안전하게 bool 값으로 바꾼다.

    `false`, `0`, `no`, `off`는 꺼짐으로 보고,
    그 외 값은 켜짐으로 본다.
    """
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


API_KEY: str = os.getenv("OPENAI_API_KEY", "").strip()
MODEL: str = os.getenv("OPENAI_REALTIME_MODEL", "gpt-realtime-mini").strip() or "gpt-realtime-mini"

WS_URL: str = f"wss://api.openai.com/v1/realtime?model={MODEL}"
AUTH_HEADER: str = f"Authorization: Bearer {API_KEY}"

# Realtime API는 현재 GA 인터페이스를 사용한다.
# 예전 beta 헤더(`OpenAI-Beta: realtime=v1`)를 보내면
# `invalid_request_error.beta_api_shape_disabled` 오류로 연결이 닫힐 수 있다.
REALTIME_HEADERS: list[str] = [AUTH_HEADER]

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

# 세션 시작 시 사용할 기본 에이전트 모드다.
# chef는 요리사 캐릭터, study는 학습도우미 캐릭터를 뜻한다.
# 실행 옵션에서 별도로 지정하면 이 값보다 실행 옵션이 우선한다.
AGENT_MODE: str = _env_value(
    "MINDMATE_AGENT_MODE",
    "MINDMATE_PERSONA",
    default="study",
)

# 메모리 서버의 `users.user_id` 값이다.
# 사용자 생성 응답으로 받은 user_id와 api_key를 그대로 .env에 저장해 사용한다.
# 고정 기본값을 코드에 넣어 두면 서버 데이터가 바뀔 때 404가 나므로,
# 반드시 `.env` 또는 운영체제 환경 변수에서 현재 사용자 값을 읽는다.
DEFAULT_USER_ID: str = _env_value(
    "MINDMATE_USER_ID",
    "DEFAULT_USER_ID",
    default="",
)

# 메모리 서버 주소다.
# 끝의 슬래시는 helper에서 경로를 붙일 때 중복되지 않도록 제거한다.
MEMORY_API_BASE_URL: str = _env_value(
    "MINDMATE_SERVER_URL",
    "MEMORY_API_BASE_URL",
    default="https://mindmate.brewertranslator.cloud/",
).rstrip("/")

# 메모리 서버가 보호된 사용자 API에서 요구하는 사용자별 API key다.
# API key는 비밀값이므로 코드에 직접 고정하지 않고 .env에서만 읽는다.
MEMORY_API_KEY: str = _env_value(
    "MINDMATE_API_KEY",
    "MEMORY_API_KEY",
    default="",
)

MEMORY_API_TIMEOUT_SECONDS: int = int(
    os.getenv("MEMORY_API_TIMEOUT_SECONDS", "10")
)

# 사용자가 없을 때 자동으로 POST /users를 호출할지 여부다.
# 이 값을 켜면 user 테이블에 새 사용자가 계속 생길 수 있으므로 기본값은 꺼둔다.
AUTO_CREATE_USER_PROFILE: bool = _env_bool("AUTO_CREATE_USER_PROFILE", False)

# 콘솔 세션이 끝났을 때 원본 세션 저장과 기억 추출을 요청할지 여부다.
# 이 값을 끄면 대화 중 단일 발화 자동 저장만 수행되고, 세션 단위 추출은 건너뛴다.
AUTO_ORGANIZE_SESSION_ON_EXIT: bool = _env_bool("AUTO_ORGANIZE_SESSION_ON_EXIT", True)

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
