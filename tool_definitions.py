"""Realtime 모델에 공개하는 도구 이름과 입력 스키마. 실행 구현은 local_tools에 있다."""

from __future__ import annotations

from typing import Any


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
