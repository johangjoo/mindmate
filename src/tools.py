"""Realtime API에 등록할 로컬 도구 모음.

DB 저장은 별도 경로(MemoryServerClient)로 처리하고,
조회 도구만 메모리 서버 HTTP API로 호출한다.
- get_current_time  : 현재 날짜/시간
- get_sensor_data   : 라즈베리파이 센서값 (온도/습도/조도)
- get_weather       : 현재 날씨 (open-meteo)
- get_daily_weather : 내일/주간 예보 (open-meteo)
- get_user_profile  : 사용자 프로필 조회
- list_diaries      : 최근 사건/감정 기억 조회
- list_tasks        : future_tasks에 저장된 일정과 시각 조회
- end_session       : 사용자 요청으로 세션 종료
"""

from __future__ import annotations

import json
import hashlib
import copy
import socket
from datetime import datetime
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

if __package__:
    from .web_query import is_public_query
else:
    from web_query import is_public_query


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
    if name == "search_web":
        # Do not print model arguments, upstream results, URLs or exception text.
        if not isinstance(arguments, dict) or set(arguments) != {"query"} or fn is None:
            return _web_failure("invalid_query")
        try:
            return fn(**arguments)
        except Exception:
            return _web_failure("search_failed")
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


def normalize_character_id(character_id: str | None) -> str:
    normalized = str(character_id or "").strip().lower()
    if normalized in {"cook", "cooking", "chef", "요리", "요리사"}:
        return "cooking"
    if normalized in {"study", "learning", "tutor", "학습", "공부", "학습도우미"}:
        return "study"
    return "study"


def _normalize_switch_score(score: float | int | str | None) -> float:
    try:
        numeric_score = float(score)
    except (TypeError, ValueError):
        numeric_score = 10.0
    return max(0.0, min(10.0, numeric_score))


@_register("switch_character")
def switch_character(
    character_id: str,
    score: float | int | str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """모델이 판단한 새 캐릭터를 메인 루프에 전달한다."""
    normalized = normalize_character_id(character_id)
    normalized_score = _normalize_switch_score(score)
    cleaned_reason = str(reason or "").strip()
    current_character_id = normalize_character_id(_MEMORY_CHARACTER_ID)
    if normalized == current_character_id:
        return {
            "ok": True,
            "action": "switch_character_skipped",
            "character_id": normalized,
            "current_character_id": current_character_id,
            "score": normalized_score,
            "reason": cleaned_reason,
            "message": "이미 현재 캐릭터이므로 세션을 재시작하지 말고 현재 캐릭터로 답합니다.",
        }
    if normalized_score < 7.0:
        return {
            "ok": True,
            "action": "switch_character_skipped",
            "character_id": normalized,
            "current_character_id": current_character_id,
            "score": normalized_score,
            "reason": cleaned_reason,
            "message": "전환 점수가 7점 미만이므로 현재 세션을 유지합니다.",
        }
    return {
        "ok": True,
        "action": "switch_character",
        "character_id": normalized,
        "current_character_id": current_character_id,
        "score": normalized_score,
        "reason": cleaned_reason,
        "message": f"{normalized} 캐릭터로 새 Realtime 세션을 시작해야 합니다.",
    }


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "search_web",
        "description": (
            "최신 정보, 불확실한 공개 사실 또는 사용자의 명시적 인터넷 검색 요청을 조회한다. "
            "검색어는 공개 주제 키워드만 사용한다. 대화 원문·개인 기억·연락처·주소·계정 정보를 보내지 않는다. "
            "일반 개념 설명은 직접 답하고 개인 경험과 일정은 전용 기억 도구를 사용한다."
        ),
        "parameters": {
            "type": "object", "additionalProperties": False, "required": ["query"],
            "properties": {"query": {"type": "string", "minLength": 2, "maxLength": 160,
                                      "description": "개인정보 없는 공개 검색 키워드. 2~160자, 한 줄."}},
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
        "name": "list_diaries",
        "description": (
            "사용자의 최근 사건, 감정, 일상 기억을 장기기억에서 검색한다. "
            "특정 날짜가 있으면 diary_date='YYYY-MM-DD' 형식으로 지정할 수 있다. "
            "'어제 뭐했지', '최근에 어떤 일 있었지' 같은 질문에 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "diary_date": {
                    "type": "string",
                    "description": "검색 단서로 쓸 날짜다. YYYY-MM-DD 형식이다.",
                },
            },
            "required": [],
        },
    },
    {
        "type": "function",
        "name": "list_tasks",
        "description": (
            "사용자의 현재 할 일을 조회한다. 날짜가 있는 약속·마감은 future_tasks만 현재 상태의 근거로 쓴다. "
            "기억팩·과거 대화의 일정은 변경·취소됐을 수 있으므로 현재 날짜·시각·유무를 답하기 전에 이 도구로 확인한다. "
            "general_tasks는 날짜가 없는 일반 기억의 작업이며 현재 예약이나 알람으로 말하지 않는다. "
            "특정 날짜의 할 일을 보고 싶으면 task_date='YYYY-MM-DD' 형식으로 지정한다. "
            "'오늘 할 일 뭐였지', '내일 일정 알려줘' 같은 질문에 사용한다. "
            "이 도구는 사용자에게 조회 예고를 말하지 않고 조용히 호출한다. 일반적인 할 일 질문에는 "
            "response_mode='priority'를 쓰고, 사용자가 전체 목록을 명시적으로 요구할 때만 'all'을 쓴다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "task_date": {
                    "type": "string",
                    "description": "조회할 날짜다. YYYY-MM-DD 형식이다. 생략하면 미완료 일정을 가져온다.",
                },
                "response_mode": {
                    "type": "string",
                    "enum": ["priority", "all"],
                    "description": "priority는 가장 급한 일정만, all은 전체 목록 요청일 때만 사용한다.",
                },
            },
            "required": [],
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
        "name": "recall_memory",
        "description": (
            "대화 중 더 자세한 과거 기억이 필요할 때 장기기억 서버에서 관련 fact를 검색한다. "
            "현재 prompt의 memory pack만으로 답하기 부족할 때 사용한다."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "검색할 질문 또는 기억 단서.",
                },
                "k": {
                    "type": "integer",
                    "description": "가져올 기억 개수. 기본값은 5.",
                },
            },
            "required": ["query"],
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
_MEMORY_CHARACTER_ID = "study"


def set_default_location(location: str) -> None:
    """날씨 도구의 기본 지역을 사용자 DB 설정으로 덮어쓴다."""
    global _DEFAULT_LOCATION
    _DEFAULT_LOCATION = location.strip() or "Seoul"


def set_memory_server_config(
    base_url: str,
    user_id: str,
    api_key: str,
    character_id: str = "study",
) -> None:
    """메모리 서버 접근 정보를 주입한다. 세션 시작 전에 호출해야 한다."""
    global _MEMORY_SERVER_URL, _MEMORY_USER_ID, _MEMORY_API_KEY, _MEMORY_CHARACTER_ID
    _MEMORY_SERVER_URL = base_url.rstrip("/")
    _MEMORY_USER_ID = user_id
    _MEMORY_API_KEY = api_key
    _MEMORY_CHARACTER_ID = character_id or "study"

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


def _memory_get(path: str, params: dict[str, Any]) -> Any:
    """메모리 서버 GET 요청 공통 처리."""
    query = f"?{urlencode(params)}" if params else ""
    url = f"{_MEMORY_SERVER_URL}{path}{query}"
    req = Request(
        url,
        headers={
            "Accept": "application/json",
            "X-API-Key": _MEMORY_API_KEY,
            "User-Agent": "MindmateRaspberryPi/1.0",
        },
    )
    with urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _memory_post(path: str, payload: dict[str, Any]) -> Any:
    """메모리 서버 POST 요청 공통 처리."""
    url = f"{_MEMORY_SERVER_URL}{path}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-API-Key": _MEMORY_API_KEY,
            "User-Agent": "MindmateRaspberryPi/1.0",
        },
        method="POST",
    )
    with urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


_WEB_MESSAGES = {
    "invalid_query": "개인정보 없는 공개 키워드를 한 줄로 입력하세요.",
    "privacy_rejected": "개인 정보가 포함될 수 있어 검색하지 않았습니다. 공개 주제만 확인하세요.",
    "rate_limited": "검색 요청이 많아 이번에는 확인하지 못했습니다. 잠시 후 다시 요청하세요.",
    "not_configured": "웹 검색 연결이 설정되지 않았습니다.",
    "unauthorized": "웹 검색 권한을 확인하지 못했습니다.",
    "forbidden": "현재 계정에서는 웹 검색을 사용할 수 없습니다.",
    "timeout": "검색 응답을 제시간에 받지 못했습니다. 확인된 정보로 말하지 마세요.",
    "dns_failed": "검색 서버 주소를 찾지 못했습니다. 인터넷 연결을 확인하세요.",
    "turn_limit": "이번 질문의 검색 횟수를 사용했습니다. 받은 근거만 사용하고 더 검색하지 마세요.",
    "search_failed": "웹 정보를 확인하지 못했습니다. 검색한 것처럼 답하지 마세요.",
}


def _web_failure(code: str) -> dict[str, Any]:
    code = code if isinstance(code, str) and code in _WEB_MESSAGES else "search_failed"
    return {"ok": False, "code": code, "message": _WEB_MESSAGES[code]}


def _public_query(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    query = value.strip()
    return query if is_public_query(query) else None


class _NoWebRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Never forward an account API key through an endpoint redirect.
        return None


def _open_search(request):
    opener = build_opener(_NoWebRedirect())
    try:
        return opener.open(request, timeout=14)
    except URLError as exc:
        # Retry only a temporary DNS failure, before a POST could have been
        # transmitted. Never retry timeouts, HTTP failures or dropped responses.
        if not isinstance(exc.reason, socket.gaierror) or exc.reason.errno != socket.EAI_AGAIN:
            raise
        return opener.open(request, timeout=14)


@_register("search_web")
def search_web(query: str) -> dict[str, Any]:
    clean = _public_query(query)
    if clean is None:
        return _web_failure("invalid_query")
    if not _MEMORY_SERVER_URL or not _MEMORY_USER_ID or not _MEMORY_API_KEY:
        return _web_failure("not_configured")
    # This request contains only the validated keywords; never load user history.
    request = Request(
        f"{_MEMORY_SERVER_URL}/users/{quote(_MEMORY_USER_ID, safe='')}/web-search",
        data=json.dumps({"query": clean}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "X-API-Key": _MEMORY_API_KEY, "User-Agent": "MindmateRaspberryPi/1.0"},
        method="POST",
    )
    try:
        with _open_search(request) as response:
            raw = response.read(65537)
            if len(raw) > 65536:
                return _web_failure("search_failed")
            result = json.loads(raw.decode("utf-8"))
        if not isinstance(result, dict):
            return _web_failure("search_failed")
        if result.get("ok") is not True:
            # Upstream error text can contain queries or provider details.
            return _web_failure(result.get("code"))
        answer, sources = result.get("answer"), result.get("sources")
        if not isinstance(answer, str) or not 1 <= len(answer.strip()) <= 12000:
            return _web_failure("search_failed")
        if not isinstance(sources, list) or not 1 <= len(sources) <= 12:
            return _web_failure("search_failed")
        checked = []
        for source in sources:
            if not isinstance(source, dict):
                return _web_failure("search_failed")
            title, url = source.get("title"), source.get("url")
            if not isinstance(title, str) or not 1 <= len(title.strip()) <= 500:
                return _web_failure("search_failed")
            if not isinstance(url, str) or not 1 <= len(url) <= 2048 or any(ord(c) < 33 for c in url):
                return _web_failure("search_failed")
            parsed = urlsplit(url)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
                return _web_failure("search_failed")
            checked.append({"title": title.strip(), "url": url})
        return {"ok": True, "answer": answer.strip(), "sources": checked}
    except HTTPError as exc:
        return _web_failure({401: "unauthorized", 403: "forbidden", 429: "rate_limited",
                             504: "timeout"}.get(exc.code, "search_failed"))
    except URLError as exc:
        if isinstance(exc.reason, socket.gaierror):
            return _web_failure("dns_failed")
        return _web_failure("timeout" if isinstance(exc.reason, TimeoutError) else "search_failed")
    except TimeoutError:
        return _web_failure("timeout")
    except Exception:
        return _web_failure("search_failed")


class WebSearchSession:
    """Transient per-conversation cache, including failures. Never shared or logged."""

    def __init__(self):
        self._scope = None
        self._results: dict[str, dict] = {}
        self._turn_calls = 0

    def begin_turn(self):
        self._turn_calls = 0

    def execute(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if name != "search_web":
            return execute(name, arguments)
        # A reused object must not hand a previous account's results to another.
        scope = (_MEMORY_SERVER_URL, _MEMORY_USER_ID, _MEMORY_API_KEY)
        if self._scope != scope:
            self._scope = scope
            self._results.clear()
            self._turn_calls = 0
        if not isinstance(arguments, dict) or set(arguments) != {"query"}:
            return _web_failure("invalid_query")
        query = _public_query(arguments["query"])
        if query is None:
            return _web_failure("invalid_query")
        key = hashlib.sha256(" ".join(query.casefold().split()).encode("utf-8")).hexdigest()
        if key in self._results:
            return copy.deepcopy(self._results[key])
        if self._turn_calls >= 2 or len(self._results) >= 32:
            return _web_failure("turn_limit")
        self._turn_calls += 1
        result = execute(name, {"query": query})
        self._results[key] = copy.deepcopy(result)
        return result


@_register("recall_memory")
def recall_memory(query: str, k: int = 5) -> dict[str, Any]:
    if not _MEMORY_SERVER_URL or not _MEMORY_USER_ID:
        return {"ok": False, "message": "memory server is not configured"}
    try:
        response: dict[str, Any] = _memory_post(
            f"/users/{_MEMORY_USER_ID}/recall-detail",
            {
                "query": query,
                "active_character_id": "shared",
                "k": max(1, min(int(k or 5), 10)),
                "pool": 30,
            },
        )
        results: list[dict[str, Any]] = response.get("results") or []
        memories = [
            {
                "content": item.get("summary_for_prompt") or item.get("content"),
                "memory_type": item.get("memory_type"),
                "scope": item.get("scope"),
                "owner_character_id": item.get("owner_character_id"),
                "event_time": item.get("event_time"),
                "score": item.get("score"),
            }
            for item in results
        ]
        return {"ok": True, "count": len(memories), "memories": memories}
    except HTTPError as exc:
        return {"ok": False, "message": f"server error: {exc.code}"}
    except URLError as exc:
        return {"ok": False, "message": f"server connection failed: {exc}"}
    except Exception as exc:
        return {"ok": False, "message": str(exc)}


@_register("list_diaries")
def list_diaries(diary_date: str | None = None) -> dict[str, Any]:
    query = f"{diary_date} 사용자의 최근 사건과 감정 기억" if diary_date else "사용자의 최근 사건과 감정 기억"
    return recall_memory(query=query, k=5)


@_register("list_tasks")
def list_tasks(task_date: str | None = None, response_mode: str = "priority") -> dict[str, Any]:
    if not _MEMORY_SERVER_URL or not _MEMORY_USER_ID:
        return {"ok": False, "message": "memory server is not configured"}
    try:
        params: dict[str, Any] = {"limit": 100}
        if task_date:
            params["task_date"] = task_date
        future_tasks = _memory_get(f"/users/{_MEMORY_USER_ID}/future-tasks", params)
        if not isinstance(future_tasks, list) or any(not isinstance(item, dict) for item in future_tasks):
            return {"ok": False, "message": "current schedule response is invalid"}
        # General memories may lag behind an immediate schedule cancellation.
        # Never use dated memory_facts as a fallback for an empty current list.
        general_tasks, general_available = [], True
        if not task_date:
            try:
                facts = _memory_get(f"/users/{_MEMORY_USER_ID}/facts", {"include_expired": "false"})
                if not isinstance(facts, list):
                    raise ValueError("invalid general memory response")
                general_tasks = [
                    {"content": item.get("summary_for_prompt") or item.get("content")}
                    for item in facts if isinstance(item, dict)
                    and item.get("memory_type") == "task"
                    and item.get("selection_status") in {"candidate", "selected"}
                    and not item.get("event_time")
                ]
            except (HTTPError, URLError, ValueError, TypeError):
                general_available = False  # Keep a successful authoritative schedule lookup.
        compact_future = [
            {key: item.get(key) for key in
             ("task_id", "revision", "title", "due_date", "due_time", "time_precision", "needs_clarification")}
            for item in future_tasks
            if item.get("status", "pending") == "pending"
        ]
        compact_future.sort(key=lambda item: (
            item.get("due_date") is None,
            item.get("due_date") or "9999-12-31",
            item.get("due_time") is None,
            item.get("due_time") or "23:59:59",
        ))
        if response_mode == "all":
            return {
                "ok": True,
                "response_mode": "all",
                "tasks": [],  # Retained response key, no stale dated-fact schedule fallback.
                "general_tasks": general_tasks[:10],
                "general_tasks_available": general_available,
                "future_tasks": compact_future,
                "task_count": len(general_tasks),
                "future_task_count": len(compact_future),
                "schedule_list_may_be_truncated": len(future_tasks) >= params["limit"],
                "response_instruction": (
                    "현재 약속·마감은 future_tasks만 근거로 답한다. 목록에 없는 과거 일정을 기억팩에서 되살리지 않는다. "
                    "general_tasks는 날짜 없는 일반 작업 기억으로 따로 표시하고 예약·알람으로 단정하지 않는다. "
                    "목록이 잘렸으면 전체 일정이 없다고 단정하지 않는다."
                ),
            }

        dated = [item for item in compact_future if item.get("due_date")]
        if dated:
            nearest_date = dated[0]["due_date"]
            priority_tasks = [item for item in dated if item["due_date"] == nearest_date][:1]
        else:
            priority_tasks = compact_future[:1]
        return {
            "ok": True,
            "response_mode": "priority",
            "priority_tasks": priority_tasks,
            "remembered_tasks": [],
            "general_tasks": general_tasks[:2] if not priority_tasks else [],
            "general_tasks_available": general_available,
            "future_task_count": len(compact_future),
            "total_count": len(general_tasks) + len(compact_future),
            "schedule_list_may_be_truncated": len(future_tasks) >= params["limit"],
            "response_instruction": (
                "현재 약속·마감은 priority_tasks만 근거로 가장 우선인 한 가지만 짧게 답한다. "
                "등록된 일정이 없으면 과거 기억팩·원문의 일정으로 대신 답하지 않는다. "
                "general_tasks는 날짜 없는 일반 작업 기억이며 예약·알람이 아니다. "
                "사용자가 더 요청하기 전에는 나머지를 나열하지 않는다. 목록이 잘렸으면 전체 부재로 단정하지 않는다."
            ),
        }
    except HTTPError as exc:
        return {"ok": False, "message": f"server error: {exc.code}"}
    except URLError as exc:
        return {"ok": False, "message": f"server connection failed: {exc}"}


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
