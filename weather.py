"""지역 이름 보정과 Open-Meteo 현재 날씨·일별 예보 조회를 담당한다."""

from __future__ import annotations

from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import urlopen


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


def _get_default_weather_location() -> str:
    """설정 파일에 적어 둔 기본 날씨 조회 지역을 가져온다."""
    try:
        from .config import DEFAULT_WEATHER_LOCATION
    except ImportError:
        from config import DEFAULT_WEATHER_LOCATION
    return DEFAULT_WEATHER_LOCATION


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


def _format_location(resolved: dict[str, Any]) -> dict[str, Any]:
    """현재 날씨와 일별 예보에서 같은 위치 응답 형식을 사용한다."""
    return {
        "name": _clean_location_text(resolved.get("name")),
        "admin1": _clean_location_text(resolved.get("admin1")),
        "country": _clean_location_text(resolved.get("country")),
        "latitude": resolved.get("latitude"),
        "longitude": resolved.get("longitude"),
    }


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
            "location": _format_location(resolved),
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

        return {
            "ok": True,
            "period": normalized_period,
            "location": _format_location(resolved),
            "forecast": daily_items[1] if normalized_period == "tomorrow" else daily_items,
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
