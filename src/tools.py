"""Realtime API에 등록할 로컬 도구 모음.

DB 저장/조회는 별도 경로(MemoryServerClient)로 처리하므로
이 파일에는 AI가 상황 판단에 사용하는 순수 유틸 도구만 포함한다.
- get_current_time  : 현재 날짜/시간
- get_sensor_data   : 라즈베리파이 센서값 (온도/습도/조도)
- get_weather       : 현재 날씨 (open-meteo)
- get_daily_weather : 내일/주간 예보 (open-meteo)
- end_session       : 사용자 요청으로 세션 종료
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


# ---------------------------------------------------------------------------
# 도구 등록 테이블
# ---------------------------------------------------------------------------

_registry: dict[str, Callable[..., Any]] = {}


def _register(name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
        _registry[name] = fn
        return fn
    return decorator


def execute(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """등록된 도구 이름을 찾아 실행하고 결과를 돌려준다."""
    fn = _registry.get(name)
    if fn is None:
        print(f"[TOOL] Unknown tool: {name}")
        return {"ok": False, "message": f"Unknown tool: {name}"}
    try:
        print(f"[TOOL] Execute: {name}({arguments})")
        result = fn(**arguments)
        print(f"[TOOL] Result: {result}")
        return result
    except Exception as exc:
        print(f"[TOOL] Execution error ({name}): {exc}")
        return {"ok": False, "message": f"Execution failed: {exc}"}


# ---------------------------------------------------------------------------
# Realtime session.update에 넘길 tool 정의 목록
# ---------------------------------------------------------------------------

@_register("end_session")
def end_session() -> dict[str, Any]:
    """사용자가 대화 종료를 요청했을 때 호출한다."""
    return {"action": "end_session"}


TOOL_DEFINITIONS: list[dict[str, Any]] = [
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
        "name": "get_sensor_data",
        "description": "라즈베리파이에 연결된 센서에서 온도, 습도, 조도 값을 읽어 온다.",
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
        "name": "get_weather",
        "description": "지정한 지역의 현재 날씨를 반환한다.",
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
        "name": "get_user_profile",
        "description": "사용자의 프로필 정보를 조회한다. 이름, 나이, 생년월일, 직업, 거주지, 생활환경, 취미 등을 반환한다.",
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "get_emotion_analysis",
        "description": (
            "사용자의 감정 분석 결과를 조회한다. "
            "주간 분석은 period_type='week', period_key='2026-W14' 형식으로 요청한다. "
            "일간 분석은 period_type='day', period_key='2026-04-12' 형식으로 요청한다. "
            "period_key를 모르면 생략하면 가장 최근 결과를 반환한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "period_type": {
                    "type": "string",
                    "enum": ["day", "week"],
                    "description": "day는 일간, week는 주간 분석이다.",
                },
                "period_key": {
                    "type": "string",
                    "description": "조회할 기간 키다. 주간은 'YYYY-WNN', 일간은 'YYYY-MM-DD' 형식이다. 생략하면 가장 최근 결과를 반환한다.",
                },
            },
            "required": ["period_type"],
        },
    },
    {
        "type": "function",
        "name": "end_session",
        "description": (
            "사용자가 대화를 끝내고 싶다고 말할 때 호출한다. "
            "'이제 그만할게', '종료해줘', '잘게', '꺼줘' 등의 표현이 해당된다. "
            "이 툴을 호출한 뒤 짧게 마무리 인사를 건네고 대화를 마친다."
        ),
        "parameters": {
            "type": "object",
            "properties": {},
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "get_daily_weather",
        "description": "지정한 지역의 내일 예보나 이번 주 예보를 반환한다.",
        "parameters": {
            "type": "object",
            "properties": {
                "period": {
                    "type": "string",
                    "enum": ["tomorrow", "week"],
                    "description": "tomorrow는 내일 예보, week는 이번 주 예보다.",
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


# ---------------------------------------------------------------------------
# 날씨 공통 유틸
# ---------------------------------------------------------------------------

_DEFAULT_LOCATION = "Seoul"

_MEMORY_SERVER_URL = ""
_MEMORY_USER_ID = ""
_MEMORY_API_KEY = ""


def set_default_location(location: str) -> None:
    """날씨 도구의 기본 지역을 사용자 DB 설정으로 덮어쓴다."""
    global _DEFAULT_LOCATION
    _DEFAULT_LOCATION = location.strip() or "Seoul"


def set_memory_server_config(base_url: str, user_id: str, api_key: str) -> None:
    """메모리 서버 접근 정보를 주입한다. 세션 시작 전에 호출해야 한다."""
    global _MEMORY_SERVER_URL, _MEMORY_USER_ID, _MEMORY_API_KEY
    _MEMORY_SERVER_URL = base_url.rstrip("/")
    _MEMORY_USER_ID = user_id
    _MEMORY_API_KEY = api_key

_WEATHER_CODE_LABELS: dict[int, str] = {
    0: "맑음", 1: "대체로 맑음", 2: "부분적으로 흐림", 3: "흐림",
    45: "안개", 48: "서리 안개",
    51: "약한 이슬비", 53: "보통 이슬비", 55: "강한 이슬비",
    61: "약한 비", 63: "보통 비", 65: "강한 비",
    71: "약한 눈", 73: "보통 눈", 75: "강한 눈", 77: "싸락눈",
    80: "약한 소나기", 81: "보통 소나기", 82: "강한 소나기",
    95: "뇌우", 96: "약한 우박을 동반한 뇌우", 99: "강한 우박을 동반한 뇌우",
}

_LOCATION_ALIASES: dict[str, str] = {
    "서울": "Seoul", "서울시": "Seoul", "서울특별시": "Seoul",
    "부산": "Busan", "부산시": "Busan", "부산광역시": "Busan",
    "대구": "Daegu", "인천": "Incheon", "인천광역시": "Incheon",
    "광주": "Gwangju", "대전": "Daejeon", "울산": "Ulsan",
    "세종": "Sejong", "세종시": "Sejong",
    "수원": "Suwon", "성남": "Seongnam", "고양": "Goyang",
    "용인": "Yongin", "창원": "Changwon", "청주": "Cheongju",
    "전주": "Jeonju", "천안": "Cheonan", "제주": "Jeju", "제주도": "Jeju",
    "안산": "Ansan",
}

_CURRENT_LOCATION_ALIASES: set[str] = {
    "현재 위치", "현재위치", "지금 위치", "지금위치", "여기", "우리 동네", "우리동네",
}


def _fetch_json(url: str) -> dict[str, Any]:
    with urlopen(url, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _normalize_location(location: str) -> str:
    normalized = location.strip()
    if not normalized or normalized in _CURRENT_LOCATION_ALIASES:
        return _DEFAULT_LOCATION
    if normalized in _LOCATION_ALIASES:
        return _LOCATION_ALIASES[normalized]
    # "경기도 안산시"처럼 행정구역 포함된 경우 부분 일치로 탐색
    for korean, english in _LOCATION_ALIASES.items():
        if korean in normalized:
            return english
    return normalized


def _resolve_location(location: str) -> dict[str, Any]:
    """도시 이름 → 위도/경도 변환 (open-meteo geocoding)."""
    name = _normalize_location(location)
    url = f"https://geocoding-api.open-meteo.com/v1/search?{urlencode({'name': name, 'count': 1, 'language': 'ko', 'format': 'json'})}"
    data = _fetch_json(url)
    results = data.get("results") or []
    if not results:
        raise ValueError(f"'{location}' 지역을 찾지 못했습니다.")
    return results[0]


# ---------------------------------------------------------------------------
# 도구 구현
# ---------------------------------------------------------------------------

@_register("get_current_time")
def get_current_time() -> dict[str, Any]:
    now = datetime.now()
    return {
        "ok": True,
        "datetime": now.strftime("%Y-%m-%d %H:%M"),
        "weekday": ["월", "화", "수", "목", "금", "토", "일"][now.weekday()],
    }


@_register("get_sensor_data")
def get_sensor_data(sensor_type: str = "all") -> dict[str, Any]:
    """실제 하드웨어 연결 전까지 mock 값을 반환한다.

    라즈베리파이 센서 연동 시 이 함수 내부만 교체하면 된다.
    """
    mock: dict[str, Any] = {
        "temperature": 22.5,
        "humidity": 55.0,
        "light": 320,
        "timestamp": datetime.now().isoformat(),
    }
    if sensor_type == "all":
        return {"ok": True, "data": mock}
    if sensor_type in mock:
        return {"ok": True, "data": {sensor_type: mock[sensor_type]}}
    return {"ok": False, "message": f"Unknown sensor type: {sensor_type}"}


@_register("get_user_profile")
def get_user_profile() -> dict[str, Any]:
    if not _MEMORY_SERVER_URL or not _MEMORY_USER_ID:
        return {"ok": False, "message": "메모리 서버가 설정되지 않았습니다."}
    url = f"{_MEMORY_SERVER_URL}/users/{_MEMORY_USER_ID}"
    try:
        req = Request(url, headers={"Accept": "application/json", "X-API-Key": _MEMORY_API_KEY, "User-Agent": "MindmateRaspberryPi/1.0"})
        with urlopen(req, timeout=10) as resp:
            data: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
        return {
            "ok": True,
            "user_name": data.get("user_name"),
            "age": data.get("age"),
            "birth_date": data.get("birth_date"),
            "job": data.get("job"),
            "location": data.get("location"),
            "living_info": data.get("living_info"),
            "habit": data.get("habit"),
        }
    except HTTPError as exc:
        return {"ok": False, "message": f"서버 오류: {exc.code}"}
    except URLError as exc:
        return {"ok": False, "message": f"서버 연결 실패: {exc}"}


@_register("get_emotion_analysis")
def get_emotion_analysis(period_type: str, period_key: str | None = None) -> dict[str, Any]:
    if not _MEMORY_SERVER_URL or not _MEMORY_USER_ID:
        return {"ok": False, "message": "메모리 서버가 설정되지 않았습니다."}
    params: dict[str, Any] = {"period_type": period_type, "limit": 1}
    if period_key:
        params["period_key"] = period_key
    url = f"{_MEMORY_SERVER_URL}/users/{_MEMORY_USER_ID}/emotion-analyses?{urlencode(params)}"
    try:
        req = Request(url, headers={"Accept": "application/json", "X-API-Key": _MEMORY_API_KEY, "User-Agent": "MindmateRaspberryPi/1.0"})
        with urlopen(req, timeout=10) as resp:
            results: list[dict[str, Any]] = json.loads(resp.read().decode("utf-8"))
        if not results:
            return {"ok": False, "message": f"{period_type} / {period_key or '최근'} 감정 분석 결과가 없습니다."}
        ea = results[0]
        return {
            "ok": True,
            "period_type": ea.get("period_type"),
            "period_key": ea.get("period_key"),
            "summary": ea.get("summary"),
            "emotion_overview": ea.get("emotion_overview"),
            "actions": ea.get("actions"),
        }
    except HTTPError as exc:
        return {"ok": False, "message": f"서버 오류: {exc.code}"}
    except URLError as exc:
        return {"ok": False, "message": f"서버 연결 실패: {exc}"}


@_register("get_weather")
def get_weather(location: str) -> dict[str, Any]:
    try:
        loc = _resolve_location(location)
        url = (
            "https://api.open-meteo.com/v1/forecast?"
            + urlencode({
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "current": "temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m",
                "timezone": "auto",
                "forecast_days": 1,
            })
        )
        data = _fetch_json(url)
        current = data["current"]
        code = int(current.get("weather_code", -1))
        return {
            "ok": True,
            "location": loc.get("name", location),
            "weather": _WEATHER_CODE_LABELS.get(code, f"날씨 코드 {code}"),
            "temperature_c": current.get("temperature_2m"),
            "feels_like_c": current.get("apparent_temperature"),
            "humidity_percent": current.get("relative_humidity_2m"),
            "wind_speed_kmh": current.get("wind_speed_10m"),
        }
    except Exception as exc:
        return {"ok": False, "message": str(exc)}


@_register("get_daily_weather")
def get_daily_weather(period: str, location: str | None = None) -> dict[str, Any]:
    try:
        loc = _resolve_location(location or _DEFAULT_LOCATION)
        forecast_days = 2 if period == "tomorrow" else 7
        url = (
            "https://api.open-meteo.com/v1/forecast?"
            + urlencode({
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
                "timezone": "auto",
                "forecast_days": forecast_days,
            })
        )
        data = _fetch_json(url)
        daily = data["daily"]
        dates = daily.get("time", [])
        codes = daily.get("weather_code", [])
        maxs = daily.get("temperature_2m_max", [])
        mins = daily.get("temperature_2m_min", [])
        prec = daily.get("precipitation_probability_max", [])

        items = [
            {
                "date": dates[i],
                "weather": _WEATHER_CODE_LABELS.get(int(codes[i]), f"코드 {codes[i]}"),
                "temp_max_c": maxs[i] if i < len(maxs) else None,
                "temp_min_c": mins[i] if i < len(mins) else None,
                "precipitation_probability_percent": prec[i] if i < len(prec) else None,
            }
            for i in range(len(dates))
        ]

        target = items[1:] if period == "tomorrow" and len(items) > 1 else items
        return {"ok": True, "location": loc.get("name", location), "forecast": target}
    except Exception as exc:
        return {"ok": False, "message": str(exc)}
