"""프로필, 장기 기억, 일정, 날씨 처리를 위한 로컬 도구 모음.

이 파일은 Realtime 모델이 직접 호출할 수 있는 함수 목록을 정의한다.
실제 데이터 저장과 조회는 DB helper 계층에 맡기고,
여기서는 모델이 이해하기 쉬운 이름과 입력 형식으로 감싸는 역할을 한다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

if __package__:
    from .agent_mode_router import normalize_agent_mode
else:
    from agent_mode_router import normalize_agent_mode

# 도구 이름과 실제 파이썬 함수를 연결해 두는 간단한 등록표다.
_registry: dict[str, Callable[..., Any]] = {}


def register(name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """도구 이름으로 함수를 등록하는 데코레이터.

    Realtime 모델이 function call을 만들면
    이 등록표를 기준으로 어떤 파이썬 함수를 실행할지 찾게 된다.
    """

    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        _registry[name] = fn
        return fn

    return decorator


_USER_ID_PROPERTY = {
    "type": "string",
    "description": "앱에서 사용하는 사용자 ID다. 비워 두면 .env에 설정된 현재 사용자 ID를 사용한다.",
}

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "get_user_profile",
        "description": "현재 .env에 연결된 사용자 프로필을 조회한다. 다른 사용자의 프로필 조회에는 사용하지 않는다.",
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": {
                    **_USER_ID_PROPERTY,
                    "description": "비워 두면 현재 사용자 ID를 사용한다. 다른 user_id는 서버에서 거절될 수 있다.",
                },
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "search_memory_facts",
        "description": (
            "사용자 질문과 관련 높은 장기 기억을 검색한다. "
            "과거의 취향, 사건, 해야 할 일, 관계, 반복 습관처럼 저장된 내용을 찾아야 할 때 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": {
                    **_USER_ID_PROPERTY,
                    "description": "비워 두면 현재 사용자 ID를 사용한다.",
                },
                "query_text": {
                    "type": "string",
                    "description": "검색할 질문이나 핵심 문장이다.",
                },
                "k": {
                    "type": "integer",
                    "description": "가져올 최대 기억 수다. 처음에는 3~5개처럼 작게 요청한다.",
                    "default": 5,
                },
                "ranking": {
                    "type": "string",
                    "enum": ["weighted", "relevance"],
                    "description": "weighted는 관련도, 최신성, 중요도를 함께 본다. relevance는 의미 유사도만 본다.",
                },
            },
            "required": ["query_text"],
        },
    },
    {
        "type": "function",
        "name": "list_memory_facts",
        "description": (
            "저장된 장기 기억 목록을 최신 순서로 조회한다. "
            "검색어가 뚜렷하지 않거나 전체적인 최근 기억을 훑어야 할 때만 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": {
                    **_USER_ID_PROPERTY,
                    "description": "비워 두면 현재 사용자 ID를 사용한다.",
                },
                "limit": {
                    "type": "integer",
                    "description": "가져올 최대 기억 수다. 보통 5~10개면 충분하다.",
                    "default": 10,
                },
                "memory_type": {
                    "type": "string",
                    "description": "task, event, preference 같은 기억 유형으로 좁히고 싶을 때 사용한다.",
                },
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "get_memory_block",
        "description": (
            "프로필, 종합 통찰, 최근 기억을 한 번에 정리한 메모리 블록을 조회한다. "
            "여러 종류의 맥락이 동시에 필요한 질문에만 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": {
                    **_USER_ID_PROPERTY,
                    "description": "비워 두면 현재 사용자 ID를 사용한다.",
                },
                "k_reflections": {
                    "type": "integer",
                    "description": "포함할 종합 통찰 최대 개수다.",
                    "default": 5,
                },
                "m_facts": {
                    "type": "integer",
                    "description": "포함할 장기 기억 최대 개수다.",
                    "default": 12,
                },
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "create_memory_note",
        "description": (
            "사용자가 명시적으로 기억해 달라고 한 내용을 저장하고 장기 기억 추출을 요청한다. "
            "대화 중 일반 발화는 자동 저장되므로, 사용자가 저장을 부탁한 경우에만 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": {
                    **_USER_ID_PROPERTY,
                    "description": "비워 두면 현재 사용자 ID를 사용한다.",
                },
                "text": {
                    "type": "string",
                    "description": "저장할 메모 본문이다.",
                },
                "note_date": {
                    "type": "string",
                    "description": "메모 날짜다. 비우면 오늘 날짜를 사용한다. 형식은 YYYY-MM-DD다.",
                },
            },
            "required": ["text"],
        },
    },
    {
        "type": "function",
        "name": "create_task",
        "description": (
            "사용자가 할 일이나 일정성 메모를 저장해 달라고 명시했을 때 사용한다. "
            "캘린더에 실제 일정을 넣어야 하는 경우에는 캘린더 도구를 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": {
                    **_USER_ID_PROPERTY,
                    "description": "비워 두면 현재 사용자 ID를 사용한다.",
                },
                "task_date": {
                    "type": "string",
                    "description": "할 일 또는 일정성 메모 날짜다. 형식은 YYYY-MM-DD다.",
                },
                "task_text": {
                    "type": "string",
                    "description": "저장할 할 일 또는 일정성 메모 본문이다.",
                },
            },
            "required": ["task_text"],
        },
    },
    {
        "type": "function",
        "name": "end_session",
        "description": (
            "사용자가 대화를 끝내려 할 때 호출한다. "
            "예: 이제 그만할게, 종료하자, 끊자, 나중에 얘기하자 같은 표현."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "switch_agent_mode",
        "description": (
            "사용자 발화가 현재 캐릭터보다 다른 캐릭터에 더 적합할 때 먼저 호출한다. "
            "요리, 식사, 재료, 레시피, 조리 관련 발화는 chef를 선택한다. "
            "공부, 과제, 시험, 개념 설명, 문제 풀이 관련 발화는 study를 선택한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["chef", "study"],
                    "description": "새로 시작할 에이전트 모드다.",
                },
                "reason": {
                    "type": "string",
                    "description": "왜 모드를 바꿔야 하는지 짧게 적는다.",
                },
                "score": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 10,
                    "description": (
                        "현재 사용자 발화가 새 모드의 주제에 얼마나 가까운지 모델이 매긴 0~10점 점수다. "
                        "7점 이상일 때만 전환한다."
                    ),
                },
            },
            "required": ["mode", "score"],
        },
    },
    {
        "type": "function",
        "name": "create_calendar_event",
        "description": (
            "일정 제목과 ISO 8601 시간 정보를 받아서 "
            "구글 캘린더에 새 일정을 추가한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "summary": {
                    "type": "string",
                    "description": "일정 제목이다.",
                },
                "start_time": {
                    "type": "string",
                    "description": "일정 시작 시간이다. ISO 8601 형식 예: 2026-04-13T15:00:00",
                },
                "end_time": {
                    "type": "string",
                    "description": "일정 종료 시간이다. 비우면 기본 길이를 사용한다.",
                },
                "description": {
                    "type": "string",
                    "description": "일정 상세 설명이다.",
                },
                "location": {
                    "type": "string",
                    "description": "일정 장소다.",
                },
                "calendar_id": {
                    "type": "string",
                    "description": "캘린더 ID다. 비우면 primary를 사용한다.",
                },
            },
            "required": ["summary", "start_time"],
        },
    },
    {
        "type": "function",
        "name": "list_calendar_events",
        "description": "구글 캘린더 일정을 조회한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "calendar_id": {
                    "type": "string",
                    "description": "조회할 캘린더 ID다. 비우면 primary를 사용한다.",
                },
                "start_time": {
                    "type": "string",
                    "description": "조회 시작 시각이다. ISO 8601 형식 예: 2026-04-17T00:00:00",
                },
                "end_time": {
                    "type": "string",
                    "description": "조회 종료 시각이다. ISO 8601 형식 예: 2026-04-18T00:00:00",
                },
                "query": {
                    "type": "string",
                    "description": "제목이나 설명에 대한 검색어다.",
                },
                "max_results": {
                    "type": "integer",
                    "description": "최대 조회 개수다.",
                    "default": 10,
                },
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "update_calendar_event",
        "description": "구글 캘린더의 기존 일정을 수정한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "event_id": {
                    "type": "string",
                    "description": "수정할 일정의 event id다.",
                },
                "calendar_id": {
                    "type": "string",
                    "description": "캘린더 ID다. 비우면 primary를 사용한다.",
                },
                "summary": {
                    "type": "string",
                    "description": "새 일정 제목이다.",
                },
                "start_time": {
                    "type": "string",
                    "description": "새 시작 시각이다. ISO 8601 형식 예: 2026-04-17T09:00:00",
                },
                "end_time": {
                    "type": "string",
                    "description": "새 종료 시각이다. ISO 8601 형식 예: 2026-04-17T12:00:00",
                },
                "description": {
                    "type": "string",
                    "description": "새 설명이다. 빈 문자열이면 제거한다.",
                },
                "location": {
                    "type": "string",
                    "description": "새 장소다. 빈 문자열이면 제거한다.",
                },
            },
            "required": ["event_id"],
        },
    },
    {
        "type": "function",
        "name": "delete_calendar_event",
        "description": "구글 캘린더의 기존 일정을 삭제한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "event_id": {
                    "type": "string",
                    "description": "삭제할 일정의 event id다.",
                },
                "calendar_id": {
                    "type": "string",
                    "description": "캘린더 ID다. 비우면 primary를 사용한다.",
                },
            },
            "required": ["event_id"],
        },
    },
    {
        "type": "function",
        "name": "get_current_time",
        "description": "현재 날짜와 시간을 반환한다.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "get_weather",
        "description": "지정한 지역의 날씨 정보를 반환한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "location": {
                    "type": "string",
                    "description": "서울, 부산처럼 조회할 지역 이름이다.",
                },
            },
            "required": ["location"],
        },
    },
    {
        "type": "function",
        "name": "get_daily_weather",
        "description": (
            "입력한 지역의 내일 예보나 이번 주 예보를 반환한다. "
            "현재 날씨가 아니라 일별 예보가 필요할 때 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "period": {
                    "type": "string",
                    "enum": ["tomorrow", "week"],
                    "description": "내일 예보는 tomorrow, 이번 주 예보는 week를 사용한다.",
                },
                "location": {
                    "type": "string",
                    "description": "서울, 부산처럼 조회할 지역 이름이다. 비우면 기본 지역을 사용한다.",
                },
            },
            "required": ["period"],
        },
    },
]


# Open-Meteo의 날씨 코드를 사람이 읽기 쉬운 한국어 설명으로 바꾼다.
_WEATHER_CODE_LABELS = {
    0: "맑음",
    1: "대체로 맑음",
    2: "부분적으로 흐림",
    3: "흐림",
    45: "안개",
    48: "서리 안개",
    51: "약한 이슬비",
    53: "보통 이슬비",
    55: "강한 이슬비",
    56: "약한 어는 이슬비",
    57: "강한 어는 이슬비",
    61: "약한 비",
    63: "보통 비",
    65: "강한 비",
    66: "약한 어는 비",
    67: "강한 어는 비",
    71: "약한 눈",
    73: "보통 눈",
    75: "강한 눈",
    77: "싸락눈",
    80: "약한 소나기",
    81: "보통 소나기",
    82: "강한 소나기",
    85: "약한 눈 소나기",
    86: "강한 눈 소나기",
    95: "뇌우",
    96: "약한 우박을 동반한 뇌우",
    99: "강한 우박을 동반한 뇌우",
}


def _db() -> tuple[Any, str]:
    """현재 설정에 맞는 DB 헬퍼와 사용자 ID를 안전하게 불러온다.

    패키지로 실행할 때와 단일 파일처럼 실행할 때 import 경로가 달라질 수 있어서
    두 경우를 모두 처리한다.
    """
    try:
        from .config import DEFAULT_USER_ID
        from .db import remote_memory_helper as db_helper
    except ImportError:
        from config import DEFAULT_USER_ID
        from db import remote_memory_helper as db_helper
    return db_helper, DEFAULT_USER_ID


def _resolve_user_id(user_id: str | None, default_user_id: str) -> str:
    """비어 있는 사용자 ID를 현재 설정된 사용자 ID로 치환한다."""
    value = (user_id or "").strip()
    return value or default_user_id


def _get_default_weather_location() -> str:
    """설정 파일에 적어 둔 기본 날씨 조회 지역을 가져온다."""
    try:
        from .config import DEFAULT_WEATHER_LOCATION
    except ImportError:
        from config import DEFAULT_WEATHER_LOCATION
    return DEFAULT_WEATHER_LOCATION


# 한글 지명이나 모호한 표현을 실제 조회 가능한 지명으로 바꾼다.
_LOCATION_ALIASES = {
    "서울": "Seoul",
    "서울시": "Seoul",
    "서울특별시": "Seoul",
    "부산": "Busan",
    "부산시": "Busan",
    "부산광역시": "Busan",
    "대구": "Daegu",
    "대구시": "Daegu",
    "인천": "Incheon",
    "인천시": "Incheon",
    "인천광역시": "Incheon",
    "광주": "Gwangju",
    "광주시": "Gwangju",
    "대전": "Daejeon",
    "대전시": "Daejeon",
    "울산": "Ulsan",
    "울산시": "Ulsan",
    "세종": "Sejong",
    "세종시": "Sejong",
    "수원": "Suwon",
    "성남": "Seongnam",
    "고양": "Goyang",
    "용인": "Yongin",
    "창원": "Changwon",
    "청주": "Cheongju",
    "전주": "Jeonju",
    "천안": "Cheonan",
    "여수": "Yeosu",
    "제주": "Jeju",
    "제주시": "Jeju",
    "제주도": "Jeju",
}

_CURRENT_LOCATION_ALIASES = {
    "현재 위치",
    "현재위치",
    "지금 위치",
    "지금위치",
    "여기",
    "우리 동네",
    "우리동네",
    "현 위치",
}

_LOCATION_TEXT_REPLACEMENTS = {
    "대한 민국": "대한민국",
    "서울 특별시": "서울특별시",
    "부산 광역시": "부산광역시",
    "대구 광역시": "대구광역시",
    "인천 광역시": "인천광역시",
    "광주 광역시": "광주광역시",
    "대전 광역시": "대전광역시",
    "울산 광역시": "울산광역시",
    "세종 특별자치시": "세종특별자치시",
    "제주 특별자치도": "제주특별자치도",
}


def _fetch_json(url: str) -> dict[str, Any]:
    """HTTP GET 요청으로 JSON을 받아와 파이썬 딕셔너리로 바꾼다."""
    with urlopen(url, timeout=10) as response:
        payload = response.read().decode("utf-8")
    try:
        import json

        return json.loads(payload)
    except Exception as exc:
        raise ValueError(f"날씨 API 응답을 JSON으로 해석하지 못했습니다: {exc}") from exc


def _normalize_weather_location(location: str) -> str:
    """사용자가 말한 지역 표현을 실제 조회 가능한 지명으로 보정한다.

    예를 들어 `서울`, `서울특별시`, `현재 위치` 같은 표현을
    Open-Meteo에서 더 잘 찾는 이름으로 바꿔 준다.
    """
    normalized = location.strip()
    if not normalized:
        return _get_default_weather_location()
    if normalized in _CURRENT_LOCATION_ALIASES:
        return _get_default_weather_location()
    return _LOCATION_ALIASES.get(normalized, normalized)


def _clean_location_text(value: Any) -> str | None:
    """위치 관련 문자열을 보기 좋게 다듬는다.

    외부 API가 띄어쓰기를 어색하게 돌려줄 때가 있어서
    자주 보이는 표현은 사람이 읽기 자연스러운 형태로 보정한다.
    """
    if value is None:
        return None

    text = " ".join(str(value).split())
    if not text:
        return None

    return _LOCATION_TEXT_REPLACEMENTS.get(text, text)


def _resolve_weather_location(location: str) -> dict[str, Any]:
    """도시 이름을 위도와 경도로 바꾼다.

    Open-Meteo의 지오코딩 API를 사용해
    사용자가 입력한 지역 이름을 실제 날씨 조회에 필요한 좌표로 변환한다.
    """
    normalized_location = _normalize_weather_location(location)
    query = urlencode(
        {
            "name": normalized_location,
            "count": 1,
            "language": "ko",
            "format": "json",
        }
    )
    url = f"https://geocoding-api.open-meteo.com/v1/search?{query}"
    data = _fetch_json(url)
    results = data.get("results") or []
    if not results:
        raise ValueError(f"'{location}' 지역을 찾지 못했습니다.")
    return results[0]


def _fetch_current_weather(latitude: float, longitude: float) -> dict[str, Any]:
    """좌표를 기준으로 현재 날씨를 조회한다."""
    query = urlencode(
        {
            "latitude": latitude,
            "longitude": longitude,
            "current": ",".join(
                [
                    "temperature_2m",
                    "relative_humidity_2m",
                    "apparent_temperature",
                    "precipitation",
                    "weather_code",
                    "wind_speed_10m",
                ]
            ),
            "timezone": "auto",
            "forecast_days": 1,
        }
    )
    url = f"https://api.open-meteo.com/v1/forecast?{query}"
    data = _fetch_json(url)
    current = data.get("current")
    if not current:
        raise ValueError("현재 날씨 정보를 받아오지 못했습니다.")
    return {
        "timezone": data.get("timezone"),
        "timezone_abbreviation": data.get("timezone_abbreviation"),
        "current": current,
    }


def _fetch_daily_weather(
    latitude: float,
    longitude: float,
    forecast_days: int,
) -> dict[str, Any]:
    """좌표를 기준으로 일별 예보를 조회한다."""
    query = urlencode(
        {
            "latitude": latitude,
            "longitude": longitude,
            "daily": ",".join(
                [
                    "weather_code",
                    "temperature_2m_max",
                    "temperature_2m_min",
                    "precipitation_probability_max",
                    "precipitation_sum",
                    "wind_speed_10m_max",
                ]
            ),
            "timezone": "auto",
            "forecast_days": forecast_days,
        }
    )
    url = f"https://api.open-meteo.com/v1/forecast?{query}"
    data = _fetch_json(url)
    daily = data.get("daily")
    if not daily:
        raise ValueError("일별 예보 정보를 받아오지 못했습니다.")
    return {
        "timezone": data.get("timezone"),
        "timezone_abbreviation": data.get("timezone_abbreviation"),
        "daily": daily,
    }


def _build_daily_forecast_items(daily: dict[str, Any]) -> list[dict[str, Any]]:
    """일별 예보 응답을 날짜별 목록으로 풀어낸다."""
    dates = daily.get("time", [])
    weather_codes = daily.get("weather_code", [])
    max_temps = daily.get("temperature_2m_max", [])
    min_temps = daily.get("temperature_2m_min", [])
    precipitation_probs = daily.get("precipitation_probability_max", [])
    precipitation_sums = daily.get("precipitation_sum", [])
    wind_speeds = daily.get("wind_speed_10m_max", [])

    items: list[dict[str, Any]] = []
    for idx, date_text in enumerate(dates):
        weather_code = int(weather_codes[idx]) if idx < len(weather_codes) else -1
        items.append(
            {
                "date": date_text,
                "weather": _WEATHER_CODE_LABELS.get(
                    weather_code,
                    f"알 수 없는 날씨 코드({weather_code})",
                ),
                "temperature_max_c": max_temps[idx] if idx < len(max_temps) else None,
                "temperature_min_c": min_temps[idx] if idx < len(min_temps) else None,
                "precipitation_probability_percent": (
                    precipitation_probs[idx] if idx < len(precipitation_probs) else None
                ),
                "precipitation_sum_mm": (
                    precipitation_sums[idx] if idx < len(precipitation_sums) else None
                ),
                "wind_speed_max_kmh": wind_speeds[idx] if idx < len(wind_speeds) else None,
            }
        )
    return items


@register("create_user_profile")
def create_user_profile(
    user_name: str,
    age: int | None = None,
    birth_date: str | None = None,
    persona: str | None = None,
    robot_name: str | None = None,
    job: str | None = None,
    living_info: str | None = None,
    location: str | None = None,
    habit: str | None = None,
) -> dict[str, Any]:
    """원격 메모리 API의 `POST /users` 스키마에 맞춰 새 사용자를 만든다.

    기본 설정에서는 helper가 자동 생성을 막는다.
    이 tool은 서버 관리자가 의도적으로 새 사용자를 만들 때만 사용할 수 있다.
    """
    try:
        db_helper, _ = _db()
        user = db_helper.create_user_profile(
            user_name=user_name,
            age=age,
            birth_date=birth_date,
            persona=persona,
            robot_name=robot_name,
            job=job,
            living_info=living_info,
            location=location,
            habit=habit,
        )
        return {"ok": True, "user": user}
    except Exception as exc:
        print(f"[도구] create_user_profile error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_user_profiles")
def list_user_profiles() -> dict[str, Any]:
    """현재 설정된 사용자만 반환한다.

    이 함수는 예전 코드 호환을 위해 남겨 둔다.
    다만 전체 사용자 목록을 모델이나 클라이언트에 보여주지 않도록
    DB helper에서 현재 .env에 연결된 사용자 프로필 1건만 가져오게 했다.
    """
    try:
        db_helper, _ = _db()
        users = db_helper.list_user_profiles()
        return {"ok": True, "count": len(users), "users": users}
    except Exception as exc:
        print(f"[도구] list_user_profiles error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_user_profile")
def get_user_profile(user_id: str | None = None) -> dict[str, Any]:
    """현재 설정된 사용자 프로필을 조회한다.

    `user_id`를 비워 두면 `.env`의 `MINDMATE_USER_ID`를 사용한다.
    다른 사용자의 user_id를 넣으면 서버의 API key 검사가 거절할 수 있다.
    """
    try:
        db_helper, _ = _db()
        user = db_helper.get_user_profile(user_id)
        return {"ok": bool(user), "user": user}
    except Exception as exc:
        print(f"[도구] get_user_profile error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("search_memory_facts")
def search_memory_facts(
    user_id: str | None = None,
    query_text: str = "",
    k: int = 5,
    ranking: str = "weighted",
) -> dict[str, Any]:
    """질문과 관련 높은 장기 기억을 검색한다.

    사용자가 과거 정보, 취향, 반복 습관, 할 일, 관계 맥락을 물을 때
    가장 먼저 사용할 수 있는 가벼운 검색 도구다.
    """
    try:
        db_helper, _ = _db()
        facts = db_helper.search_memory_facts(
            user_id=user_id,
            query_text=query_text,
            k=k,
            ranking=ranking,
        )
        return {"ok": True, "count": len(facts), "facts": facts}
    except Exception as exc:
        print(f"[도구] search_memory_facts error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_memory_facts")
def list_memory_facts(
    user_id: str | None = None,
    limit: int = 10,
    memory_type: str | None = None,
) -> dict[str, Any]:
    """저장된 장기 기억 목록을 조회한다.

    검색어가 애매하거나 최근 저장된 내용을 전체적으로 훑어야 할 때만 사용한다.
    """
    try:
        db_helper, _ = _db()
        facts = db_helper.list_memory_facts(
            user_id=user_id,
            limit=limit,
            memory_type=memory_type,
        )
        return {"ok": True, "count": len(facts), "facts": facts}
    except Exception as exc:
        print(f"[도구] list_memory_facts error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_memory_block")
def get_memory_block(
    user_id: str | None = None,
    k_reflections: int = 5,
    m_facts: int = 12,
) -> dict[str, Any]:
    """세션 지시문에 넣기 좋은 메모리 블록을 조회한다.

    여러 종류의 맥락이 함께 필요할 때 쓰는 종합 조회 도구다.
    단순한 과거 정보 질문에는 `search_memory_facts`가 더 가볍다.
    """
    try:
        db_helper, _ = _db()
        memory_block = db_helper.get_memory_block(
            user_id=user_id,
            k_reflections=k_reflections,
            m_facts=m_facts,
        )
        return {"ok": True, "memory_block": memory_block}
    except Exception as exc:
        print(f"[도구] get_memory_block error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("create_memory_note")
def create_memory_note(
    user_id: str | None = None,
    text: str = "",
    note_date: str | None = None,
) -> dict[str, Any]:
    """사용자가 명시적으로 저장을 부탁한 메모를 장기 기억 후보로 저장한다."""
    try:
        db_helper, _ = _db()
        result = db_helper.create_memory_note(
            user_id=user_id,
            text=text,
            note_date=note_date,
        )
        return {"ok": True, **result}
    except Exception as exc:
        print(f"[도구] create_memory_note error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("ingest_text")
def ingest_text(
    user_id: str | None = None,
    raw_text: str = "",
    interaction_date: str | None = None,
) -> dict[str, Any]:
    """호환용 도구: 대화 원문 한 줄을 단일 turn 세션으로 저장한다."""
    try:
        db_helper, _ = _db()
        interaction = db_helper.ingest_text(
            user_id=user_id,
            raw_text=raw_text,
            interaction_date=interaction_date,
        )
        return {"ok": True, "interaction": interaction}
    except Exception as exc:
        print(f"[도구] ingest_text error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_interactions")
def list_interactions(
    user_id: str | None = None,
    limit: int = 5,
    interaction_date: str | None = None,
) -> dict[str, Any]:
    """사용자의 대화 원문을 조회한다.

    대화 원문은 길어서 토큰을 많이 쓸 수 있다.
    그래서 기본 조회 개수는 작게 두고, 사용자가 실제 발화 내용을 물을 때만 사용한다.
    """
    try:
        db_helper, _ = _db()
        interactions = db_helper.list_interactions(
            user_id=user_id,
            limit=limit,
            interaction_date=interaction_date,
        )
        return {"ok": True, "count": len(interactions), "interactions": interactions}
    except Exception as exc:
        print(f"[도구] list_interactions error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("create_diary")
def create_diary(
    user_id: str | None = None,
    diary_text: str = "",
    diary_date: str | None = None,
) -> dict[str, Any]:
    """호환용 도구: 활동 메모를 장기 기억 후보로 저장한다."""
    try:
        db_helper, _ = _db()
        diary = db_helper.create_diary(
            user_id=user_id,
            diary_text=diary_text,
            diary_date=diary_date,
        )
        return {"ok": True, "diary": diary}
    except Exception as exc:
        print(f"[도구] create_diary error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_diaries")
def list_diaries(
    user_id: str | None = None,
    limit: int = 10,
    diary_date: str | None = None,
) -> dict[str, Any]:
    """호환용 도구: 활동 관련 장기 기억을 예전 요약 형태로 조회한다.

    새 도구를 사용할 수 있는 경우에는 `search_memory_facts`를 우선 사용한다.
    """
    try:
        db_helper, _ = _db()
        diaries = db_helper.list_diaries(
            user_id=user_id,
            limit=limit,
            diary_date=diary_date,
        )
        return {"ok": True, "count": len(diaries), "diaries": diaries}
    except Exception as exc:
        print(f"[도구] list_diaries error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("create_task")
def create_task(
    user_id: str | None = None,
    task_text: str = "",
    task_date: str | None = None,
) -> dict[str, Any]:
    """할 일이나 일정성 메모를 장기 기억 후보로 저장한다."""
    try:
        db_helper, _ = _db()
        task = db_helper.create_task(
            user_id=user_id,
            task_text=task_text,
            task_date=task_date,
        )
        return {"ok": True, "task": task}
    except Exception as exc:
        print(f"[도구] create_task error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_tasks")
def list_tasks(
    user_id: str | None = None,
    limit: int = 10,
    task_date: str | None = None,
) -> dict[str, Any]:
    """호환용 도구: task 유형 장기 기억을 예전 할 일 형태로 조회한다.

    새 도구를 사용할 수 있는 경우에는 `search_memory_facts`나 `list_memory_facts`를 우선 사용한다.
    """
    try:
        db_helper, _ = _db()
        tasks = db_helper.list_tasks(
            user_id=user_id,
            limit=limit,
            task_date=task_date,
        )
        return {"ok": True, "count": len(tasks), "tasks": tasks}
    except Exception as exc:
        print(f"[도구] list_tasks error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_user_context")
def get_user_context(
    user_id: str | None = None,
    interaction_limit: int = 3,
    diary_limit: int = 10,
    task_limit: int = 10,
    emotion_limit: int = 10,
) -> dict[str, Any]:
    """호환용 도구: 프로필과 메모리 블록을 함께 가져온다.

    새 도구를 사용할 수 있는 경우에는 `get_memory_block`을 우선 사용한다.
    """
    try:
        db_helper, _ = _db()
        context = db_helper.get_user_context(
            user_id=user_id,
            interaction_limit=interaction_limit,
            diary_limit=diary_limit,
            task_limit=task_limit,
            emotion_limit=emotion_limit,
        )
        return {"ok": True, "context": context}
    except Exception as exc:
        print(f"[도구] get_user_context error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_emotion_analysis")
def get_emotion_analysis(
    user_id: str | None = None,
    period_type: str = "",
    period_key: str | None = None,
) -> dict[str, Any]:
    """호환용 도구: 별도 감정 분석 결과를 조회한다.

    현재 기본 메모리 API는 별도 감정 분석 목록을 제공하지 않으므로,
    조회 결과가 없으면 사용자에게 준비되지 않은 기능이라고 안내한다.
    """
    normalized_period_type = (period_type or "").strip().lower()
    if normalized_period_type not in {"day", "week"}:
        return {
            "ok": False,
            "message": "period_type은 'day' 또는 'week'만 사용할 수 있습니다.",
        }

    try:
        db_helper, _ = _db()
        analyses = db_helper.list_emotion_analyses(
            user_id=user_id,
            limit=1,
            period_type=normalized_period_type,
            period_key=period_key,
        )
        if not analyses:
            return {
                "ok": False,
                "message": "조회 조건에 맞는 감정 분석 결과가 없습니다.",
                "period_type": normalized_period_type,
                "period_key": period_key,
            }
        return {
            "ok": True,
            "emotion_analysis": analyses[0],
        }
    except Exception as exc:
        print(f"[도구] get_emotion_analysis error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("end_session")
def end_session() -> dict[str, Any]:
    """사용자가 대화를 끝내려는 의도를 모델이 감지했을 때 호출한다.

    handler는 이 결과의 `action` 값을 보고 메인 입력 루프를 종료할 수 있다.
    """
    return {
        "ok": True,
        "action": "end_session",
        "message": "사용자가 대화 종료를 요청했습니다.",
    }


def _normalize_switch_score(score: Any) -> float:
    """모델이 넘긴 전환 점수를 0~10 범위의 숫자로 안전하게 정리한다."""
    try:
        numeric_score = float(score)
    except (TypeError, ValueError):
        numeric_score = 0.0
    return max(0.0, min(10.0, numeric_score))


@register("switch_agent_mode")
def switch_agent_mode(
    mode: str,
    score: float | int | str,
    reason: str | None = None,
) -> dict[str, Any]:
    """모델이 판단한 새 캐릭터 모드를 메인 루프에 전달한다.

    이 함수 자체는 WebSocket을 직접 닫지 않는다. 도구 실행은 별도 worker
    thread에서 일어나므로, 실제 재연결은 입력 루프를 관리하는 main.py가 맡는다.
    """
    normalized_mode = normalize_agent_mode(mode)
    normalized_score = _normalize_switch_score(score)
    cleaned_reason = str(reason or "").strip()

    if normalized_score < 7.0:
        return {
            "ok": True,
            "action": "switch_agent_mode_skipped",
            "mode": normalized_mode,
            "score": normalized_score,
            "reason": cleaned_reason,
            "message": "전환 점수가 7점 미만이므로 현재 세션을 유지합니다.",
        }

    return {
        "ok": True,
        "action": "switch_agent_mode",
        "mode": normalized_mode,
        "score": normalized_score,
        "reason": cleaned_reason,
        "message": f"{normalized_mode} 모드로 새 Realtime 세션을 시작해야 합니다.",
    }


@register("create_calendar_event")
def create_calendar_event(
    summary: str,
    start_time: str,
    end_time: str | None = None,
    description: str | None = None,
    location: str | None = None,
    calendar_id: str | None = None,
) -> dict[str, Any]:
    """구글 캘린더에 새 일정을 추가한다."""
    try:
        if __package__:
            from . import google_calendar_helper
        else:
            import google_calendar_helper

        event = google_calendar_helper.create_calendar_event(
            summary=summary,
            start_time=start_time,
            end_time=end_time,
            description=description,
            location=location,
            calendar_id=calendar_id,
        )
        return {"ok": True, "event": event}
    except Exception as exc:
        print(f"[도구] create_calendar_event error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("list_calendar_events")
def list_calendar_events(
    calendar_id: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    query: str | None = None,
    max_results: int = 10,
) -> dict[str, Any]:
    """구글 캘린더 일정을 조회한다."""
    try:
        if __package__:
            from . import google_calendar_helper
        else:
            import google_calendar_helper

        result = google_calendar_helper.list_calendar_events(
            calendar_id=calendar_id,
            start_time=start_time,
            end_time=end_time,
            query=query,
            max_results=max_results,
        )
        return {"ok": True, **result}
    except Exception as exc:
        print(f"[도구] list_calendar_events error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("update_calendar_event")
def update_calendar_event(
    event_id: str,
    calendar_id: str | None = None,
    summary: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    description: str | None = None,
    location: str | None = None,
) -> dict[str, Any]:
    """구글 캘린더 기존 일정을 수정한다."""
    try:
        if __package__:
            from . import google_calendar_helper
        else:
            import google_calendar_helper

        event = google_calendar_helper.update_calendar_event(
            event_id=event_id,
            calendar_id=calendar_id,
            summary=summary,
            start_time=start_time,
            end_time=end_time,
            description=description,
            location=location,
        )
        return {"ok": True, "event": event}
    except Exception as exc:
        print(f"[도구] update_calendar_event error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("delete_calendar_event")
def delete_calendar_event(
    event_id: str,
    calendar_id: str | None = None,
) -> dict[str, Any]:
    """구글 캘린더 기존 일정을 삭제한다."""
    try:
        if __package__:
            from . import google_calendar_helper
        else:
            import google_calendar_helper

        result = google_calendar_helper.delete_calendar_event(
            event_id=event_id,
            calendar_id=calendar_id,
        )
        return {"ok": True, **result}
    except Exception as exc:
        print(f"[도구] delete_calendar_event error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_current_time")
def get_current_time() -> dict[str, Any]:
    """현재 날짜와 시간을 반환한다."""
    now = datetime.now()
    return {
        "ok": True,
        "datetime": now.strftime("%Y-%m-%d %H:%M"),
        "iso": now.isoformat(),
        "weekday": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][now.weekday()],
    }


@register("get_weather")
def get_weather(location: str) -> dict[str, Any]:
    """입력한 지역의 실제 현재 날씨를 조회한다.

    처리 순서는 다음과 같다.
    1. 지역 이름을 위도/경도로 변환한다.
    2. 해당 좌표의 현재 날씨를 받아온다.
    3. 모델이 바로 설명하기 쉬운 형태로 정리해 돌려준다.
    """
    try:
        resolved = _resolve_weather_location(location)
        weather_data = _fetch_current_weather(
            latitude=float(resolved["latitude"]),
            longitude=float(resolved["longitude"]),
        )
        current = weather_data["current"]
        weather_code = int(current.get("weather_code", -1))
        weather_label = _WEATHER_CODE_LABELS.get(weather_code, f"알 수 없는 날씨 코드({weather_code})")

        return {
            "ok": True,
            "location": {
                "name": _clean_location_text(resolved.get("name")),
                "admin1": _clean_location_text(resolved.get("admin1")),
                "country": _clean_location_text(resolved.get("country")),
                "latitude": resolved.get("latitude"),
                "longitude": resolved.get("longitude"),
            },
            "weather": weather_label,
            "temperature_c": current.get("temperature_2m"),
            "feels_like_c": current.get("apparent_temperature"),
            "humidity_percent": current.get("relative_humidity_2m"),
            "precipitation_mm": current.get("precipitation"),
            "wind_speed_kmh": current.get("wind_speed_10m"),
            "observed_at": current.get("time"),
            "timezone": weather_data.get("timezone"),
            "timezone_abbreviation": weather_data.get("timezone_abbreviation"),
            "source": "Open-Meteo",
        }
    except (ValueError, HTTPError, URLError) as exc:
        print(f"[도구] get_weather error: {exc}")
        return {
            "ok": False,
            "location": location,
            "message": str(exc),
        }


@register("get_daily_weather")
def get_daily_weather(
    period: str,
    location: str | None = None,
) -> dict[str, Any]:
    """입력한 지역의 내일 또는 이번 주 일별 예보를 조회한다."""
    normalized_period = (period or "").strip().lower()
    if normalized_period not in {"tomorrow", "week"}:
        return {
            "ok": False,
            "message": "period는 'tomorrow' 또는 'week'만 사용할 수 있습니다.",
        }

    try:
        resolved_location_input = location or _get_default_weather_location()
        resolved = _resolve_weather_location(resolved_location_input)
        forecast_days = 2 if normalized_period == "tomorrow" else 7
        weather_data = _fetch_daily_weather(
            latitude=float(resolved["latitude"]),
            longitude=float(resolved["longitude"]),
            forecast_days=forecast_days,
        )
        daily_items = _build_daily_forecast_items(weather_data["daily"])

        if normalized_period == "tomorrow":
            if len(daily_items) < 2:
                raise ValueError("내일 예보 데이터를 충분히 받아오지 못했습니다.")
            target_forecast = daily_items[1]
            return {
                "ok": True,
                "period": "tomorrow",
                "location": {
                    "name": _clean_location_text(resolved.get("name")),
                    "admin1": _clean_location_text(resolved.get("admin1")),
                    "country": _clean_location_text(resolved.get("country")),
                    "latitude": resolved.get("latitude"),
                    "longitude": resolved.get("longitude"),
                },
                "forecast": target_forecast,
                "timezone": weather_data.get("timezone"),
                "timezone_abbreviation": weather_data.get("timezone_abbreviation"),
                "source": "Open-Meteo",
            }

        return {
            "ok": True,
            "period": "week",
            "location": {
                "name": _clean_location_text(resolved.get("name")),
                "admin1": _clean_location_text(resolved.get("admin1")),
                "country": _clean_location_text(resolved.get("country")),
                "latitude": resolved.get("latitude"),
                "longitude": resolved.get("longitude"),
            },
            "forecast": daily_items,
            "timezone": weather_data.get("timezone"),
            "timezone_abbreviation": weather_data.get("timezone_abbreviation"),
            "source": "Open-Meteo",
        }
    except (ValueError, HTTPError, URLError) as exc:
        print(f"[도구] get_daily_weather error: {exc}")
        return {
            "ok": False,
            "period": normalized_period,
            "location": location,
            "message": str(exc),
        }


def execute(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """등록된 도구 이름을 찾아 실제 함수를 실행한다."""
    fn = _registry.get(name)
    if fn is None:
        print(f"[도구] 알 수 없는 도구: {name}")
        return {"ok": False, "message": f"알 수 없는 도구입니다: {name}"}

    try:
        result = fn(**arguments)
        return result
    except Exception as exc:
        print(f"[도구] 도구 실행 오류 ({name}): {exc}")
        return {"ok": False, "message": f"도구 실행에 실패했습니다: {exc}"}
