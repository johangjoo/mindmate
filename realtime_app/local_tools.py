"""프로필, 대화 요약, 원문 메시지 저장을 위한 로컬 도구 모음.

이 파일은 Realtime 모델이 직접 호출할 수 있는 함수 목록을 정의한다.
실제 데이터 저장과 조회는 `db_helper.py`에 맡기고,
여기서는 모델이 이해하기 쉬운 이름과 입력 형식으로 감싸는 역할을 한다.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen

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
    "description": "앱에서 사용하는 사용자 ID다. 비워 두면 기본 사용자 ID를 사용한다.",
}

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "upsert_user_profile",
        "description": (
            "사용자 프로필을 새로 만들거나 기존 내용을 갱신한다. "
            "회원가입, 초기 설정, 페르소나 변경 같은 상황에서 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": _USER_ID_PROPERTY,
                "name": {"type": "string", "description": "사용자 표시 이름이다."},
                "age": {"type": "integer", "description": "알고 있는 경우 사용자 나이다."},
                "job": {"type": "string", "description": "사용자의 직업이나 역할이다."},
                "persona": {
                    "type": "string",
                    "description": "이 사용자에게 맞춰 둘 AI의 성격이나 말투 설정이다.",
                },
                "profile": {
                    "type": "object",
                    "description": "앞으로 확장할 추가 프로필 정보다.",
                },
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "get_user_profile",
        "description": "저장된 사용자 프로필을 조회한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": _USER_ID_PROPERTY,
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "save_raw_message",
        "description": (
            "원문 대화 한 줄을 raw_messages 테이블에 저장한다. "
            "사용자 발화나 AI 응답을 그대로 남겨 두고 싶을 때 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": _USER_ID_PROPERTY,
                "interaction_id": {
                    "type": "string",
                    "description": "한 번의 대화 묶음이나 턴을 구분하는 ID다.",
                },
                "role": {
                    "type": "string",
                    "enum": ["system", "user", "assistant", "tool"],
                    "description": "이 메시지를 말한 주체 역할이다.",
                },
                "content": {
                    "type": "string",
                    "description": "실제로 저장할 원문 메시지다.",
                },
                "sequence_no": {
                    "type": "integer",
                    "description": "한 interaction 안에서의 순서 번호다. 없으면 자동으로 붙인다.",
                },
                "metadata": {
                    "type": "object",
                    "description": "나중에 확장할 추가 메시지 정보다.",
                },
            },
            "required": ["role", "content"],
        },
    },
    {
        "type": "function",
        "name": "save_conversation_summary",
        "description": (
            "장기기억으로 남길 가치가 있는 대화 요약을 conversation_summaries 테이블에 저장한다. "
            "일정, 취향, 프로필, 중요한 사실 정리에 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": _USER_ID_PROPERTY,
                "interaction_id": {
                    "type": "string",
                    "description": "이 요약이 어떤 대화 턴에서 나왔는지 연결하는 ID다.",
                },
                "category": {
                    "type": "string",
                    "description": "요약 분류다. 예: preference, schedule, profile",
                },
                "summary_text": {
                    "type": "string",
                    "description": "오래 기억할 수 있도록 정리한 한두 문장 요약이다.",
                },
                "tasks": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "대화에서 추출한 해야 할 일 목록이다.",
                },
                "keywords": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "나중에 검색할 때 사용할 핵심 키워드 목록이다.",
                },
                "importance": {
                    "type": "number",
                    "description": "이 기억이 얼마나 중요한지 나타내는 점수다. 0.0부터 1.0 사이 값을 쓴다.",
                },
                "source_message_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "이 요약을 만들 때 참고한 원문 메시지 ID 목록이다.",
                },
                "metadata": {
                    "type": "object",
                    "description": "추가 메타데이터를 저장할 확장 영역이다.",
                },
            },
            "required": ["summary_text"],
        },
    },
    {
        "type": "function",
        "name": "search_conversation_summaries",
        "description": "저장된 대화 요약을 키워드나 분류로 검색한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": _USER_ID_PROPERTY,
                "query": {
                    "type": "string",
                    "description": "찾고 싶은 키워드나 문장 일부다.",
                },
                "category": {
                    "type": "string",
                    "description": "원하는 경우 특정 분류만 골라 검색한다.",
                },
                "limit": {
                    "type": "integer",
                    "description": "최대 몇 개까지 가져올지 정한다.",
                    "default": 5,
                },
            },
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "search_raw_messages",
        "description": "원문 메시지 테이블에서 실제 발화 내용을 검색한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": _USER_ID_PROPERTY,
                "query": {
                    "type": "string",
                    "description": "원문에서 찾고 싶은 키워드나 문장 일부다.",
                },
                "role": {
                    "type": "string",
                    "enum": ["system", "user", "assistant", "tool"],
                    "description": "원하는 경우 특정 역할의 메시지만 검색한다.",
                },
                "limit": {
                    "type": "integer",
                    "description": "최대 몇 개까지 가져올지 정한다.",
                    "default": 10,
                },
            },
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "get_user_conversation_context",
        "description": (
            "한 사용자의 프로필, 최근 요약, 최근 원문 메시지를 한 번에 가져온다. "
            "응답 전에 기억 맥락을 빠르게 붙여야 할 때 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "user_id": _USER_ID_PROPERTY,
                "summary_limit": {
                    "type": "integer",
                    "description": "가져올 최근 요약 행 개수다.",
                    "default": 5,
                },
                "message_limit": {
                    "type": "integer",
                    "description": "가져올 최근 원문 메시지 행 개수다.",
                    "default": 10,
                },
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "get_sensor_data",
        "description": "온도, 습도, 조도 같은 센서 값을 읽어 온다.",
        "parameters": {
            "type": "object",
            "properties": {
                "sensor_type": {
                    "type": "string",
                    "enum": ["temperature", "humidity", "light", "all"],
                    "description": "읽고 싶은 센서 종류다.",
                },
            },
            "required": ["sensor_type"],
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
    """DB 헬퍼와 기본 사용자 ID를 안전하게 불러온다.

    패키지로 실행할 때와 단일 파일처럼 실행할 때 import 경로가 달라질 수 있어서
    두 경우를 모두 처리한다.
    """
    try:
        from .config import DEFAULT_USER_ID
        from .db import db_helper
    except ImportError:
        from config import DEFAULT_USER_ID
        from db import db_helper
    return db_helper, DEFAULT_USER_ID


def _resolve_user_id(user_id: str | None, default_user_id: str) -> str:
    """비어 있는 사용자 ID를 기본 사용자 ID로 치환한다."""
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


@register("upsert_user_profile")
def upsert_user_profile(
    user_id: str | None = None,
    name: str | None = None,
    age: int | None = None,
    job: str | None = None,
    persona: str | None = None,
    profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """사용자 프로필 한 건을 생성하거나 수정한다."""
    try:
        db_helper, default_user_id = _db()
        resolved_user_id = _resolve_user_id(user_id, default_user_id)
        user = db_helper.upsert_user_profile(
            user_id=resolved_user_id,
            name=name,
            age=age,
            job=job,
            persona=persona,
            profile=profile,
        )
        return {"ok": True, "user": user}
    except Exception as exc:
        print(f"[FUNC_CALL] upsert_user_profile error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_user_profile")
def get_user_profile(user_id: str | None = None) -> dict[str, Any]:
    """사용자 프로필을 한 건 조회한다."""
    try:
        db_helper, default_user_id = _db()
        resolved_user_id = _resolve_user_id(user_id, default_user_id)
        user = db_helper.get_user_profile(resolved_user_id)
        return {"ok": bool(user), "user": user, "user_id": resolved_user_id}
    except Exception as exc:
        print(f"[FUNC_CALL] get_user_profile error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("save_raw_message")
def save_raw_message(
    role: str,
    content: str,
    user_id: str | None = None,
    interaction_id: str | None = None,
    sequence_no: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """원문 메시지 한 줄을 저장한다."""
    try:
        db_helper, default_user_id = _db()
        resolved_user_id = _resolve_user_id(user_id, default_user_id)
        message = db_helper.save_raw_message(
            user_id=resolved_user_id,
            role=role,
            content=content,
            interaction_id=interaction_id,
            sequence_no=sequence_no,
            metadata=metadata,
        )
        return {"ok": True, "message": message}
    except Exception as exc:
        print(f"[FUNC_CALL] save_raw_message error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("save_conversation_summary")
def save_conversation_summary(
    summary_text: str,
    user_id: str | None = None,
    interaction_id: str | None = None,
    category: str = "conversation",
    tasks: list[str] | None = None,
    keywords: list[str] | None = None,
    importance: float = 1.0,
    source_message_ids: list[str] | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """장기기억용 대화 요약 한 건을 저장한다."""
    try:
        db_helper, default_user_id = _db()
        resolved_user_id = _resolve_user_id(user_id, default_user_id)
        summary = db_helper.save_conversation_summary(
            user_id=resolved_user_id,
            summary_text=summary_text,
            interaction_id=interaction_id,
            category=category,
            tasks=tasks,
            keywords=keywords,
            importance=importance,
            source_message_ids=source_message_ids,
            metadata=metadata,
        )
        return {"ok": True, "summary": summary}
    except Exception as exc:
        print(f"[FUNC_CALL] save_conversation_summary error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("search_conversation_summaries")
def search_conversation_summaries(
    query: str,
    user_id: str | None = None,
    category: str | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """대화 요약 테이블에서 장기기억 후보를 검색한다."""
    try:
        db_helper, default_user_id = _db()
        resolved_user_id = _resolve_user_id(user_id, default_user_id)
        results = db_helper.search_conversation_summaries(
            user_id=resolved_user_id,
            query=query,
            category=category,
            limit=limit,
        )
        return {"ok": True, "count": len(results), "results": results}
    except Exception as exc:
        print(f"[FUNC_CALL] search_conversation_summaries error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("search_raw_messages")
def search_raw_messages(
    query: str,
    user_id: str | None = None,
    role: str | None = None,
    limit: int = 10,
) -> dict[str, Any]:
    """원문 메시지 테이블에서 발화 내용을 검색한다."""
    try:
        db_helper, default_user_id = _db()
        resolved_user_id = _resolve_user_id(user_id, default_user_id)
        results = db_helper.search_raw_messages(
            user_id=resolved_user_id,
            query=query,
            role=role,
            limit=limit,
        )
        return {"ok": True, "count": len(results), "results": results}
    except Exception as exc:
        print(f"[FUNC_CALL] search_raw_messages error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("get_user_conversation_context")
def get_user_conversation_context(
    user_id: str | None = None,
    summary_limit: int = 5,
    message_limit: int = 10,
) -> dict[str, Any]:
    """프로필, 최근 요약, 최근 원문 메시지를 한 번에 묶어 가져온다."""
    try:
        db_helper, default_user_id = _db()
        resolved_user_id = _resolve_user_id(user_id, default_user_id)
        context = db_helper.get_user_context(
            user_id=resolved_user_id,
            summary_limit=summary_limit,
            message_limit=message_limit,
        )
        return {"ok": True, "context": context}
    except Exception as exc:
        print(f"[FUNC_CALL] get_user_conversation_context error: {exc}")
        return {"ok": False, "message": str(exc)}


@register("save_conversation_memory")
def save_conversation_memory(
    category: str,
    normalized_fact: str,
    user_id: str | None = None,
    interaction_id: str | None = None,
    keywords: list[str] | None = None,
    confidence: float = 1.0,
    tasks: list[str] | None = None,
) -> dict[str, Any]:
    """기존 이름을 유지하기 위한 호환용 저장 함수다.

    내부적으로는 새 구조의 `save_conversation_summary`를 호출한다.
    """
    return save_conversation_summary(
        summary_text=normalized_fact,
        user_id=user_id,
        interaction_id=interaction_id,
        category=category,
        keywords=keywords,
        importance=confidence,
        tasks=tasks,
    )


@register("get_conversation_history")
def get_conversation_history(
    keyword: str,
    user_id: str | None = None,
    category: str | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """기존 이름을 유지하기 위한 호환용 검색 함수다.

    내부적으로는 새 구조의 `search_conversation_summaries`를 호출한다.
    """
    return search_conversation_summaries(
        query=keyword,
        user_id=user_id,
        category=category,
        limit=limit,
    )


@register("get_sensor_data")
def get_sensor_data(sensor_type: str = "all") -> dict[str, Any]:
    """실제 하드웨어 연결 전까지는 예시 센서 값을 돌려준다."""
    mock_data = {
        "temperature": 22.5,
        "humidity": 55.0,
        "light": 320,
        "timestamp": datetime.now().isoformat(),
    }
    if sensor_type == "all":
        return {"ok": True, "data": mock_data}
    if sensor_type in mock_data:
        return {"ok": True, "data": {sensor_type: mock_data[sensor_type]}}
    return {"ok": False, "message": f"Unknown sensor type: {sensor_type}"}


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
        print(f"[FUNC_CALL] get_weather error: {exc}")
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
        print(f"[FUNC_CALL] get_daily_weather error: {exc}")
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
        print(f"[FUNC_CALL] Unknown tool: {name}")
        return {"ok": False, "message": f"Unknown tool: {name}"}

    try:
        print(f"[FUNC_CALL] Execute: {name}({arguments})")
        result = fn(**arguments)
        print(f"[FUNC_CALL] Result: {result}")
        return result
    except Exception as exc:
        print(f"[FUNC_CALL] Execution error ({name}): {exc}")
        return {"ok": False, "message": f"Execution failed: {exc}"}
