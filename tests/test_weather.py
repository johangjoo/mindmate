"""HTTP만 대체하여 날씨 도구의 요청과 공개 응답을 검증한다."""

from __future__ import annotations

from contextlib import redirect_stdout
import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from mindmate import config, local_tools, weather


class WeatherTest(unittest.TestCase):
    def setUp(self) -> None:
        self.location = {
            "name": " 서울  ", "admin1": "서울 특별시", "country": "대한 민국",
            "latitude": 37.5, "longitude": 127.0,
        }
        self.location_result = {
            "name": "서울", "admin1": "서울특별시", "country": "대한민국",
            "latitude": 37.5, "longitude": 127.0,
        }
        self.current = {
            "timezone": "Asia/Seoul", "timezone_abbreviation": "KST",
            "current": {
                "weather_code": 0, "temperature_2m": 22, "apparent_temperature": 21,
                "relative_humidity_2m": 45, "precipitation": 0,
                "wind_speed_10m": 4, "time": "2026-10-25T12:00",
            },
        }
        self.daily = {
            "timezone": "Asia/Seoul", "timezone_abbreviation": "KST",
            "daily": {
                "time": ["2026-10-25", "2026-10-26", "2026-10-27"],
                "weather_code": [0, 61, 999], "temperature_2m_max": [22, 20, 19],
                "temperature_2m_min": [12, 11, 10],
                "precipitation_probability_max": [0, 80, 10],
                "precipitation_sum": [0, 5, 0], "wind_speed_10m_max": [4, 8, 6],
            },
        }
        self.requests: list[tuple[str, dict[str, list[str]]]] = []

    def responses(self, forecast: dict, *, geocoding: dict | None = None):
        """실제 URL 인자를 기록하고 네트워크 대신 JSON 바이트를 반환한다."""
        def open_response(url: str, timeout: int):
            self.assertEqual(timeout, 10)
            parsed = urlsplit(url)
            self.requests.append((parsed.hostname, parse_qs(parsed.query)))
            data = forecast
            if parsed.hostname == "geocoding-api.open-meteo.com":
                data = {"results": [self.location]} if geocoding is None else geocoding
            else:
                self.assertEqual(parsed.hostname, "api.open-meteo.com")
            return io.BytesIO(json.dumps(data).encode("utf-8"))

        return patch.object(weather, "urlopen", side_effect=open_response)

    def test_current_weather_remains_available_through_tool_dispatch(self) -> None:
        with self.responses(self.current):
            result = local_tools.execute("get_weather", {"location": "서울"})
        self.assertEqual(result, {
            "ok": True, "location": self.location_result, "weather": "맑음",
            "temperature_c": 22, "feels_like_c": 21, "humidity_percent": 45,
            "precipitation_mm": 0, "wind_speed_kmh": 4,
            "observed_at": "2026-10-25T12:00", "timezone": "Asia/Seoul",
            "timezone_abbreviation": "KST", "source": "Open-Meteo",
        })
        self.assertEqual(self.requests[0][1]["name"], ["Seoul"])
        self.assertEqual(self.requests[1][1]["latitude"], ["37.5"])
        self.assertEqual(self.requests[1][1]["forecast_days"], ["1"])

    def test_empty_and_current_location_use_configured_default(self) -> None:
        for location in ("", "   ", "현재 위치", "우리동네"):
            with self.subTest(location=location), patch.object(config, "DEFAULT_WEATHER_LOCATION", "Busan"), self.responses(self.current):
                self.assertTrue(local_tools.get_weather(location)["ok"])
                self.assertEqual(self.requests[-2][1]["name"], ["Busan"])

    def test_tomorrow_selects_second_day_and_default_location(self) -> None:
        with patch.object(config, "DEFAULT_WEATHER_LOCATION", "Busan"), self.responses(self.daily):
            result = local_tools.get_daily_weather(" TOMORROW ")
        self.assertEqual(result["location"], self.location_result)
        self.assertEqual(result["period"], "tomorrow")
        self.assertEqual(result["forecast"], {
            "date": "2026-10-26", "weather": "약한 비", "temperature_max_c": 20,
            "temperature_min_c": 11, "precipitation_probability_percent": 80,
            "precipitation_sum_mm": 5, "wind_speed_max_kmh": 8,
        })
        self.assertEqual(self.requests[0][1]["name"], ["Busan"])
        self.assertEqual(self.requests[1][1]["forecast_days"], ["2"])

    def test_week_preserves_days_and_unknown_weather_code(self) -> None:
        with self.responses(self.daily):
            result = local_tools.execute("get_daily_weather", {"period": "week", "location": "서울"})
        self.assertTrue(result["ok"])
        self.assertEqual(result["location"], self.location_result)
        self.assertEqual([day["date"] for day in result["forecast"]], ["2026-10-25", "2026-10-26", "2026-10-27"])
        self.assertEqual(result["forecast"][2]["weather"], "알 수 없는 날씨 코드(999)")
        self.assertEqual(self.requests[1][1]["forecast_days"], ["7"])

    def test_short_daily_arrays_preserve_missing_values(self) -> None:
        self.daily["daily"] = {"time": ["2026-10-25", "2026-10-26"], "weather_code": [0]}
        with self.responses(self.daily):
            forecast = weather.get_daily_weather("tomorrow", "서울")["forecast"]
        self.assertEqual(forecast, {
            "date": "2026-10-26", "weather": "알 수 없는 날씨 코드(-1)",
            "temperature_max_c": None, "temperature_min_c": None,
            "precipitation_probability_percent": None, "precipitation_sum_mm": None,
            "wind_speed_max_kmh": None,
        })

    def test_invalid_period_does_not_make_requests(self) -> None:
        with patch.object(weather, "urlopen", side_effect=AssertionError("예상 밖 네트워크")):
            for period in ("today", "", None):
                self.assertEqual(weather.get_daily_weather(period), {
                    "ok": False, "message": "period는 'tomorrow' 또는 'week'만 사용할 수 있습니다.",
                })

    def test_missing_location_is_reported_without_forecast_request(self) -> None:
        with self.responses(self.current, geocoding={}), redirect_stdout(io.StringIO()):
            result = weather.get_weather("없는도시")
        self.assertEqual(result, {"ok": False, "location": "없는도시", "message": "'없는도시' 지역을 찾지 못했습니다."})
        self.assertEqual(len(self.requests), 1)

    def test_missing_forecast_data_returns_existing_error_shape(self) -> None:
        cases = [
            ({}, lambda: weather.get_weather("서울"), "현재 날씨 정보를 받아오지 못했습니다."),
            ({}, lambda: weather.get_daily_weather("week", "서울"), "일별 예보 정보를 받아오지 못했습니다."),
            ({"daily": {"time": ["2026-10-25"]}}, lambda: weather.get_daily_weather("tomorrow", "서울"), "내일 예보 데이터를 충분히 받아오지 못했습니다."),
        ]
        for data, call, message in cases:
            with self.subTest(message=message), self.responses(data), redirect_stdout(io.StringIO()):
                result = call()
                self.assertFalse(result["ok"])
                self.assertEqual(result["message"], message)
                self.assertEqual(result["location"], "서울")

    def test_invalid_json_and_http_errors_are_tool_failures(self) -> None:
        for error in (URLError("offline"), HTTPError("https://example.invalid", 503, "unavailable", {}, None)):
            with self.subTest(error=type(error).__name__), patch.object(weather, "urlopen", side_effect=error), redirect_stdout(io.StringIO()):
                self.assertFalse(local_tools.get_weather("서울")["ok"])
                result = local_tools.get_daily_weather(" WEEK ", "서울")
                self.assertEqual(result["period"], "week")
                self.assertFalse(result["ok"])
        with patch.object(weather, "urlopen", return_value=io.BytesIO(b"not json")), redirect_stdout(io.StringIO()):
            result = local_tools.get_weather("서울")
        self.assertFalse(result["ok"])
        self.assertIn("JSON으로 해석하지 못했습니다", result["message"])


if __name__ == "__main__":
    unittest.main()
