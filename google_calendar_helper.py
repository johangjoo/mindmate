"""구글 캘린더 OAuth 인증과 일정 CRUD를 담당하는 helper 모듈."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if __package__:
    from .config import (
        GOOGLE_CALENDAR_CREDENTIALS_PATH,
        GOOGLE_CALENDAR_DEFAULT_DURATION_MINUTES,
        GOOGLE_CALENDAR_ID,
        GOOGLE_CALENDAR_TIMEZONE,
        GOOGLE_CALENDAR_TOKEN_PATH,
    )
else:
    from config import (
        GOOGLE_CALENDAR_CREDENTIALS_PATH,
        GOOGLE_CALENDAR_DEFAULT_DURATION_MINUTES,
        GOOGLE_CALENDAR_ID,
        GOOGLE_CALENDAR_TIMEZONE,
        GOOGLE_CALENDAR_TOKEN_PATH,
    )


# 현재 프로젝트는 일정 생성/조회/수정/삭제가 모두 필요하므로 전체 calendar scope를 사용한다.
SCOPES = ["https://www.googleapis.com/auth/calendar"]


def _load_google_modules():
    """구글 캘린더 연동에 필요한 패키지를 지연 import 한다.

    앱이 구글 캘린더 기능을 쓰지 않는 경우에는 불필요한 import 실패가
    프로그램 시작 단계로 번지지 않도록 실제 사용 시점에만 불러온다.
    """
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError
    except ImportError as exc:
        raise RuntimeError(
            "구글 캘린더 패키지가 설치되어 있지 않습니다. "
            "google-api-python-client, google-auth-oauthlib, "
            "google-auth-httplib2를 설치해 주세요."
        ) from exc

    return Request, Credentials, InstalledAppFlow, build, HttpError


def _credentials_path() -> Path:
    """OAuth 클라이언트 정보가 들어 있는 credentials.json 경로를 확인한다."""
    path = Path(GOOGLE_CALENDAR_CREDENTIALS_PATH).expanduser().resolve()
    if not path.exists():
        raise RuntimeError(
            "구글 캘린더 credentials.json 파일을 찾지 못했습니다. "
            f"현재 경로: {path}"
        )
    return path


def _token_path() -> Path:
    """사용자 토큰을 저장할 파일 경로를 준비한다."""
    path = Path(GOOGLE_CALENDAR_TOKEN_PATH).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _calendar_timezone():
    """설정된 캘린더 타임존 객체를 돌려준다.

    Windows 환경이나 일부 Python 설치에서는 zoneinfo 데이터가 없어서
    `Asia/Seoul` 같은 이름 기반 타임존을 바로 만들지 못할 수 있다.
    그런 경우를 대비해 자주 쓰는 타임존은 고정 오프셋으로 안전하게 대체한다.
    """
    try:
        return ZoneInfo(GOOGLE_CALENDAR_TIMEZONE)
    except ZoneInfoNotFoundError:
        if GOOGLE_CALENDAR_TIMEZONE == "Asia/Seoul":
            return timezone(timedelta(hours=9), name="Asia/Seoul")
        if GOOGLE_CALENDAR_TIMEZONE == "UTC":
            return timezone.utc
        raise RuntimeError(
            f"{GOOGLE_CALENDAR_TIMEZONE} 타임존 정보를 찾지 못했습니다. "
            "tzdata 패키지를 설치하거나 GOOGLE_CALENDAR_TIMEZONE 값을 조정해 주세요."
        )


def _normalize_datetime_text(value: str, *, field_name: str = "datetime") -> str:
    """입력된 날짜/시간 문자열을 캘린더 API에 맞는 ISO 8601 형태로 정규화한다.

    - `Z`가 붙은 UTC 문자열도 허용한다.
    - 타임존이 없으면 `GOOGLE_CALENDAR_TIMEZONE` 기준의 로컬 시각으로 해석한다.
    - 결과는 항상 오프셋이 포함된 문자열로 반환한다.
    """
    raw = str(value or "").strip()
    if not raw:
        raise ValueError(f"{field_name} 값이 비어 있습니다.")

    timezone_info = _calendar_timezone()
    parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone_info)
    else:
        parsed = parsed.astimezone(timezone_info)

    return parsed.isoformat(timespec="seconds")


def _resolve_start_end(start_time: str, end_time: str | None) -> tuple[str, str]:
    """시작/종료 시간을 확정한다.

    종료 시간이 비어 있으면 설정 파일의 기본 일정 길이
    `GOOGLE_CALENDAR_DEFAULT_DURATION_MINUTES`를 사용한다.
    """
    normalized_start = _normalize_datetime_text(start_time, field_name="start_time")
    if end_time:
        normalized_end = _normalize_datetime_text(end_time, field_name="end_time")
        _validate_time_order(normalized_start, normalized_end)
        return normalized_start, normalized_end

    start_dt = datetime.fromisoformat(normalized_start)
    end_dt = start_dt + timedelta(
        minutes=max(1, GOOGLE_CALENDAR_DEFAULT_DURATION_MINUTES)
    )
    return normalized_start, end_dt.isoformat(timespec="seconds")


def _normalize_optional_datetime(
    value: str | None,
    *,
    field_name: str,
) -> str | None:
    """선택 입력 날짜/시간을 정규화한다.

    빈 문자열이나 `None`이면 그대로 `None`을 돌려준다.
    """
    if value is None:
        return None

    raw = str(value).strip()
    if not raw:
        return None

    return _normalize_datetime_text(raw, field_name=field_name)


def _validate_time_order(start_text: str, end_text: str) -> None:
    """시작 시간이 종료 시간보다 늦지 않은지 검사한다."""
    start_dt = datetime.fromisoformat(start_text)
    end_dt = datetime.fromisoformat(end_text)
    if end_dt < start_dt:
        raise ValueError("종료 시간이 시작 시간보다 빠를 수 없습니다.")


def _event_to_dict(event: dict[str, Any], calendar_id: str) -> dict[str, Any]:
    """구글 캘린더 원본 이벤트를 앱에서 쓰기 쉬운 dict로 줄여 반환한다."""
    return {
        "id": event.get("id"),
        "calendar_id": calendar_id,
        "summary": event.get("summary"),
        "description": event.get("description"),
        "location": event.get("location"),
        "status": event.get("status"),
        "start": event.get("start"),
        "end": event.get("end"),
        "html_link": event.get("htmlLink"),
        "raw": event,
    }


def _http_error_detail(exc: Exception) -> str:
    """googleapiclient HttpError에서 사람이 읽기 쉬운 상세 메시지를 꺼낸다."""
    detail = ""
    if getattr(exc, "content", None):
        detail = exc.content.decode("utf-8", errors="replace")
    if detail:
        return f"{exc} / {detail}"
    return str(exc)


def get_calendar_service():
    """OAuth 토큰을 확인한 뒤 Calendar API service 객체를 만든다.

    동작 순서는 아래와 같다.
    1. 저장된 사용자 토큰 파일이 있으면 먼저 읽는다.
    2. 토큰이 만료됐지만 refresh token이 있으면 자동 갱신한다.
    3. refresh token 자체가 만료되었거나 취소되었으면 기존 토큰 파일을 지우고 다시 로그인한다.
    4. 토큰이 없거나 scope가 맞지 않으면 브라우저 로그인으로 다시 인증한다.
    4. 최종 토큰을 파일에 저장해 다음 실행에서 재사용한다.
    """
    Request, Credentials, InstalledAppFlow, build, _ = _load_google_modules()

    creds = None
    token_path = _token_path()

    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        granted_scopes = set(getattr(creds, "scopes", []) or [])

        # 예전에 더 좁은 scope로 발급된 토큰이 남아 있으면 새로 인증하도록 비운다.
        if not set(SCOPES).issubset(granted_scopes):
            creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as exc:
                # Google이 invalid_grant를 돌려주는 대표적인 경우는 아래와 같다.
                # 1. 사용자가 Google 계정 보안 설정에서 앱 권한을 취소했다.
                # 2. refresh token이 너무 오래되었거나 더 이상 유효하지 않다.
                # 3. OAuth 클라이언트 설정이 바뀌어 기존 토큰을 사용할 수 없다.
                #
                # 이런 토큰은 다시 refresh할 수 없으므로 파일을 삭제하고
                # 아래 브라우저 로그인 흐름으로 새 토큰을 발급받는다.
                message = str(exc)
                if "invalid_grant" not in message:
                    raise
                try:
                    token_path.unlink(missing_ok=True)
                except OSError:
                    pass
                creds = None

        if not creds or not creds.valid:
            # 여기로 오면 토큰이 아예 없거나, 기존 토큰을 사용할 수 없는 상태다.
            # run_local_server는 로컬 브라우저를 열어 Google 로그인을 진행한다.
            # 인증이 끝나면 새 access token과 refresh token을 token 파일에 저장한다.
            flow = InstalledAppFlow.from_client_secrets_file(
                str(_credentials_path()),
                SCOPES,
            )
            creds = flow.run_local_server(port=0)

        token_path.write_text(creds.to_json(), encoding="utf-8")

    return build("calendar", "v3", credentials=creds)


def create_calendar_event(
    summary: str,
    start_time: str,
    end_time: str | None = None,
    description: str | None = None,
    location: str | None = None,
    calendar_id: str | None = None,
) -> dict[str, Any]:
    """구글 캘린더에 새 일정을 만든다."""
    if not str(summary or "").strip():
        raise ValueError("summary 값이 비어 있습니다.")

    _, _, _, _, HttpError = _load_google_modules()
    service = get_calendar_service()
    resolved_start, resolved_end = _resolve_start_end(start_time, end_time)
    target_calendar_id = (calendar_id or GOOGLE_CALENDAR_ID).strip() or GOOGLE_CALENDAR_ID

    # Google Calendar API가 기대하는 일정 본문 형식에 맞춰 payload를 만든다.
    event_body: dict[str, Any] = {
        "summary": str(summary).strip(),
        "start": {
            "dateTime": resolved_start,
            "timeZone": GOOGLE_CALENDAR_TIMEZONE,
        },
        "end": {
            "dateTime": resolved_end,
            "timeZone": GOOGLE_CALENDAR_TIMEZONE,
        },
    }
    if description:
        event_body["description"] = str(description).strip()
    if location:
        event_body["location"] = str(location).strip()

    try:
        created = (
            service.events()
            .insert(calendarId=target_calendar_id, body=event_body)
            .execute()
        )
    except HttpError as exc:
        raise RuntimeError(
            f"구글 캘린더 일정 생성에 실패했습니다: {_http_error_detail(exc)}"
        ) from exc

    return _event_to_dict(created, target_calendar_id)


def list_calendar_events(
    calendar_id: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    query: str | None = None,
    max_results: int = 10,
) -> dict[str, Any]:
    """조건에 맞는 캘린더 일정을 조회한다.

    `start_time`, `end_time`는 모두 ISO 8601 문자열이어야 한다.
    둘 다 비우면 현재 시각 이후 일정부터 조회한다.
    """
    _, _, _, _, HttpError = _load_google_modules()
    service = get_calendar_service()
    target_calendar_id = (calendar_id or GOOGLE_CALENDAR_ID).strip() or GOOGLE_CALENDAR_ID

    time_min = _normalize_optional_datetime(start_time, field_name="start_time")
    time_max = _normalize_optional_datetime(end_time, field_name="end_time")

    if time_min is None:
        time_min = datetime.now(_calendar_timezone()).isoformat(timespec="seconds")
    if time_max is not None:
        _validate_time_order(time_min, time_max)

    try:
        response = (
            service.events()
            .list(
                calendarId=target_calendar_id,
                timeMin=time_min,
                timeMax=time_max,
                q=(query or "").strip() or None,
                singleEvents=True,
                orderBy="startTime",
                maxResults=max(1, min(int(max_results), 50)),
            )
            .execute()
        )
    except HttpError as exc:
        raise RuntimeError(
            f"구글 캘린더 일정 조회에 실패했습니다: {_http_error_detail(exc)}"
        ) from exc

    items = response.get("items", [])
    return {
        "calendar_id": target_calendar_id,
        "count": len(items),
        "events": [_event_to_dict(item, target_calendar_id) for item in items],
    }


def update_calendar_event(
    event_id: str,
    calendar_id: str | None = None,
    summary: str | None = None,
    start_time: str | None = None,
    end_time: str | None = None,
    description: str | None = None,
    location: str | None = None,
) -> dict[str, Any]:
    """기존 캘린더 일정을 수정한다."""
    if not str(event_id or "").strip():
        raise ValueError("event_id 값이 비어 있습니다.")

    _, _, _, _, HttpError = _load_google_modules()
    service = get_calendar_service()
    target_calendar_id = (calendar_id or GOOGLE_CALENDAR_ID).strip() or GOOGLE_CALENDAR_ID
    normalized_event_id = str(event_id).strip()

    try:
        existing = (
            service.events()
            .get(calendarId=target_calendar_id, eventId=normalized_event_id)
            .execute()
        )
    except HttpError as exc:
        raise RuntimeError(
            f"수정 대상 일정 조회에 실패했습니다: {_http_error_detail(exc)}"
        ) from exc

    updated = dict(existing)

    if summary is not None and str(summary).strip():
        updated["summary"] = str(summary).strip()

    # description/location은 빈 문자열이 들어오면 값을 지우는 쪽으로 해석한다.
    if description is not None:
        text = str(description).strip()
        if text:
            updated["description"] = text
        else:
            updated.pop("description", None)

    if location is not None:
        text = str(location).strip()
        if text:
            updated["location"] = text
        else:
            updated.pop("location", None)

    if start_time is not None or end_time is not None:
        current_start = (
            existing.get("start", {}).get("dateTime")
            or existing.get("start", {}).get("date")
        )
        current_end = (
            existing.get("end", {}).get("dateTime")
            or existing.get("end", {}).get("date")
        )
        if not current_start:
            raise ValueError("기존 일정의 시작 시간이 비어 있어 수정할 수 없습니다.")

        resolved_start, resolved_end = _resolve_start_end(
            start_time or current_start,
            end_time or current_end,
        )
        updated["start"] = {
            "dateTime": resolved_start,
            "timeZone": GOOGLE_CALENDAR_TIMEZONE,
        }
        updated["end"] = {
            "dateTime": resolved_end,
            "timeZone": GOOGLE_CALENDAR_TIMEZONE,
        }

    try:
        result = (
            service.events()
            .update(
                calendarId=target_calendar_id,
                eventId=normalized_event_id,
                body=updated,
            )
            .execute()
        )
    except HttpError as exc:
        raise RuntimeError(
            f"구글 캘린더 일정 수정에 실패했습니다: {_http_error_detail(exc)}"
        ) from exc

    return _event_to_dict(result, target_calendar_id)


def delete_calendar_event(
    event_id: str,
    calendar_id: str | None = None,
) -> dict[str, Any]:
    """기존 캘린더 일정을 삭제한다."""
    if not str(event_id or "").strip():
        raise ValueError("event_id 값이 비어 있습니다.")

    _, _, _, _, HttpError = _load_google_modules()
    service = get_calendar_service()
    target_calendar_id = (calendar_id or GOOGLE_CALENDAR_ID).strip() or GOOGLE_CALENDAR_ID
    normalized_event_id = str(event_id).strip()

    try:
        service.events().delete(
            calendarId=target_calendar_id,
            eventId=normalized_event_id,
        ).execute()
    except HttpError as exc:
        raise RuntimeError(
            f"구글 캘린더 일정 삭제에 실패했습니다: {_http_error_detail(exc)}"
        ) from exc

    return {
        "deleted": True,
        "event_id": normalized_event_id,
        "calendar_id": target_calendar_id,
    }


def build_event_payload_for_debug(
    summary: str,
    start_time: str,
    end_time: str | None = None,
    description: str | None = None,
    location: str | None = None,
) -> str:
    """디버그용으로 실제 전송될 일정 payload를 문자열로 만들어 돌려준다."""
    resolved_start, resolved_end = _resolve_start_end(start_time, end_time)
    payload = {
        "summary": summary,
        "description": description,
        "location": location,
        "start": {
            "dateTime": resolved_start,
            "timeZone": GOOGLE_CALENDAR_TIMEZONE,
        },
        "end": {
            "dateTime": resolved_end,
            "timeZone": GOOGLE_CALENDAR_TIMEZONE,
        },
    }
    return json.dumps(payload, ensure_ascii=False, indent=2)
