"""Pydantic 요청·응답 스키마.

Swagger UI에서 각 필드 설명과 예시를 한국어로 표시하고,
응답 구조도 명시하여 API 문서를 완성합니다.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 요청 스키마 (Request)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class UserProfileCreate(BaseModel):
    """사용자 프로필 생성 요청."""

    user_name: str = Field(
        description="사용자 실명 또는 닉네임. (`user_name`)",
        examples=["김민수"],
    )
    age: int | None = Field(
        default=None,
        ge=0,
        description="사용자 나이. 선택 사항. (`age`)",
        examples=[23],
    )
    birth_date: date | None = Field(
        default=None,
        description="생년월일. YYYY-MM-DD 형식. 선택 사항. (`birth_date`)",
        examples=["2002-03-15"],
    )
    persona: str | None = Field(
        default=None,
        description=(
            "AI 어시스턴트의 말투·성격 지시문. 세션 프롬프트에 그대로 삽입됩니다. "
            "선택 사항. (`persona`)"
        ),
        examples=["친한 친구처럼 반말로 편하게 대화해줘."],
    )
    robot_name: str | None = Field(
        default=None,
        description="사용자가 로봇을 부르는 이름. 세션 프롬프트에 사용됩니다. 선택 사항. (`robot_name`)",
        examples=["진석"],
    )
    job: str | None = Field(
        default=None,
        description="직업 또는 역할. 맥락 파악에 사용됩니다. 선택 사항. (`job`)",
        examples=["대학생"],
    )
    living_info: str | None = Field(
        default=None,
        description="거주 환경 요약. 선택 사항. (`living_info`)",
        examples=["가족과 함께 거주 중인 4학년 대학생."],
    )
    location: str | None = Field(
        default=None,
        description="주요 거주 지역 또는 도시명. 날씨 조회 기본값으로도 사용됩니다. 선택 사항. (`location`)",
        examples=["경기도 안산시"],
    )
    habit: str | None = Field(
        default=None,
        description=(
            "평소 취미·생활 습관 요약. 감정 분석 결과의 action 추천 시 개인화에 사용됩니다. "
            "선택 사항. (`habit`)"
        ),
        examples=["주말에 등산하거나 유튜브로 요리 영상 보는 걸 좋아함."],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "user_name": "김민수",
                "age": 23,
                "birth_date": "2002-03-15",
                "persona": "친한 친구처럼 반말로 편하게 대화해줘.",
                "robot_name": "진석",
                "job": "대학생",
                "living_info": "가족과 함께 거주 중인 4학년 대학생.",
                "location": "경기도 안산시",
                "habit": "주말에 등산하거나 유튜브로 요리 영상 보는 걸 좋아함.",
            }
        }
    }


class TextIngestCreate(BaseModel):
    """사용자 발화 원문 저장 요청."""

    interaction_date: date | None = Field(
        default=None,
        description=(
            "대화를 기록할 날짜. YYYY-MM-DD 형식. "
            "생략하면 요청 시각 기준 오늘 날짜로 저장됩니다. (`interaction_date`)"
        ),
        examples=["2026-04-12"],
    )
    raw_text: str = Field(
        description=(
            "음성 인식으로 얻은 사용자 발화 원문. "
            "같은 날짜로 여러 번 호출하면 기존 텍스트 뒤에 줄바꿈으로 누적됩니다. (`raw_text`)"
        ),
        examples=["오늘 저녁 7시에 엄마한테 전화해야 해."],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "interaction_date": "2026-04-12",
                "raw_text": "오늘 저녁 7시에 엄마한테 전화해야 해.",
            }
        }
    }


class TaskCreate(BaseModel):
    """할 일 저장 요청."""

    task_date: date | None = Field(
        default=None,
        description=(
            "할 일을 기록할 날짜. YYYY-MM-DD 형식. "
            "생략하면 오늘 날짜로 저장됩니다. (`task_date`)"
        ),
        examples=["2026-04-12"],
    )
    task_text: str = Field(
        description=(
            "저장할 할 일 텍스트. "
            "같은 날짜로 여러 번 호출하면 기존 내용 뒤에 이어붙습니다. (`task_text`)"
        ),
        examples=["저녁 7시에 엄마 전화하기."],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "task_date": "2026-04-12",
                "task_text": "저녁 7시에 엄마 전화하기.",
            }
        }
    }


class DiaryCreate(BaseModel):
    """일기 저장 요청."""

    diary_date: date | None = Field(
        default=None,
        description=(
            "일기를 기록할 날짜. YYYY-MM-DD 형식. "
            "생략하면 오늘 날짜로 저장됩니다. (`diary_date`)"
        ),
        examples=["2026-04-12"],
    )
    diary_text: str = Field(
        description=(
            "저장할 일기 텍스트. "
            "같은 날짜로 여러 번 호출하면 기존 내용 뒤에 이어붙습니다. (`diary_text`)"
        ),
        examples=["오늘은 피곤했지만 집에서 쉬고 나니 좀 나아졌다."],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "diary_date": "2026-04-12",
                "diary_text": "오늘은 피곤했지만 집에서 쉬고 나니 좀 나아졌다.",
            }
        }
    }


class EmotionAnalysisCreate(BaseModel):
    """감정 분석 저장 요청.

    - **day**: `summary` + `emotion_overview` 채움. `actions`는 생략(null).
    - **week**: 세 필드 모두 채움.
    - 같은 `(period_type, period_key)` 조합으로 다시 저장하면 **덮어씁니다** (upsert).
    """

    period_type: Literal["day", "week"] = Field(
        description="집계 기간 단위. `day`(일별) / `week`(주별). (`period_type`)",
        examples=["week"],
    )
    period_key: str = Field(
        description=(
            "기간 식별 키. "
            "day → `2026-04-12` (YYYY-MM-DD), "
            "week → `2026-W15` (ISO 주차) 형식을 권장합니다. (`period_key`)"
        ),
        examples=["2026-W15"],
    )
    summary: str = Field(
        description=(
            "해당 기간의 행동·감정 한 줄 요약. "
            "예: \"이번 주는 슬픔과 놀람 감정이 주로 반복되며 긴장과 불안이 함께 나타난 한 주였습니다.\" (`summary`)"
        ),
        examples=["이번 주는 슬픔과 놀람 감정이 주로 반복되며 긴장과 불안이 함께 나타난 한 주였습니다."],
    )
    emotion_overview: str = Field(
        description=(
            "감정 흐름·반복 체크·패턴 관찰 등 상세 분석 내용. "
            "예: \"감정이 슬픔과 놀람을 중심으로 반복되었으며, 긴장과 불안이 지속되는 패턴이 관찰되었습니다.\" (`emotion_overview`)"
        ),
        examples=["감정이 슬픔과 놀람을 중심으로 반복되었으며, 긴장과 불안이 지속되는 패턴이 관찰되었습니다."],
    )
    actions: str | None = Field(
        default=None,
        description=(
            "추천 행동 목록. **week에서만 사용**, day는 생략(null)합니다. "
            "산책, 독서 등 구체적인 활동을 자유 문자열로 저장합니다. (`actions`)"
        ),
        examples=["산책 30분, 좋아하는 책 읽기, 가벼운 스트레칭"],
    )

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "period_type": "day",
                    "period_key": "2026-04-12",
                    "summary": "오늘은 피로감이 두드러지며 집중력이 낮았던 하루였습니다.",
                    "emotion_overview": "피로 감정이 오전부터 지속되었으며, 오후에 불안이 일시적으로 나타났습니다.",
                    "actions": None,
                },
                {
                    "period_type": "week",
                    "period_key": "2026-W15",
                    "summary": "이번 주는 슬픔과 놀람 감정이 주로 반복되며 긴장과 불안이 함께 나타난 한 주였습니다.",
                    "emotion_overview": "감정이 슬픔과 놀람을 중심으로 반복되었으며, 긴장과 불안이 지속되는 패턴이 관찰되었습니다.",
                    "actions": "산책 30분, 좋아하는 책 읽기, 가벼운 스트레칭",
                },
            ]
        }
    }


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# 응답 스키마 (Response)  ← Swagger에서 응답 구조를 보여주기 위해 추가
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class UserProfileResponse(BaseModel):
    """사용자 프로필 응답."""

    user_id: str = Field(description="사용자 고유 ID. `.env`의 `MINDMATE_USER_ID`에 설정하는 값. (`user_id`)")
    user_name: str = Field(description="사용자 실명 또는 닉네임. (`user_name`)")
    age: int | None = Field(default=None, description="나이. (`age`)")
    birth_date: str | None = Field(default=None, description="생년월일. YYYY-MM-DD. (`birth_date`)")
    persona: str | None = Field(default=None, description="AI 말투·성격 지시문. (`persona`)")
    robot_name: str | None = Field(default=None, description="로봇 호출명. (`robot_name`)")
    job: str | None = Field(default=None, description="직업. (`job`)")
    living_info: str | None = Field(default=None, description="거주 환경. (`living_info`)")
    location: str | None = Field(default=None, description="거주 지역. (`location`)")
    habit: str | None = Field(default=None, description="취미·생활 습관. (`habit`)")
    created_at: str = Field(description="생성 시각. ISO 8601 UTC. (`created_at`)")


class UserCreatedResponse(UserProfileResponse):
    """사용자 생성 직후 응답. API 키를 한 번만 포함합니다."""

    api_key: str = Field(
        description=(
            "발급된 API 키. 생성 시 **한 번만** 반환됩니다. "
            "`.env`의 `MINDMATE_API_KEY`에 저장하세요. (`api_key`)"
        )
    )


class InteractionResponse(BaseModel):
    """날짜별 대화 기록 응답."""

    user_id: str = Field(description="사용자 ID. (`user_id`)")
    interaction_date: str = Field(description="대화 날짜. YYYY-MM-DD. (`interaction_date`)")
    conversation_text: str = Field(
        description=(
            "누적된 대화 원문. 한 줄 형식: `[ISO시각] USER: 발화내용`. "
            "같은 날짜에 저장할수록 줄바꿈으로 누적됩니다. (`conversation_text`)"
        )
    )


class DiaryResponse(BaseModel):
    """날짜별 일기 응답."""

    user_id: str = Field(description="사용자 ID. (`user_id`)")
    diary_date: str = Field(description="일기 날짜. YYYY-MM-DD. (`diary_date`)")
    diary_text: str = Field(
        description=(
            "누적된 일기 텍스트. 한 줄 형식: `[ISO시각] DIARY: 내용`. (`diary_text`)"
        )
    )


class TaskResponse(BaseModel):
    """날짜별 할 일 응답."""

    user_id: str = Field(description="사용자 ID. (`user_id`)")
    task_date: str = Field(description="할 일 날짜. YYYY-MM-DD. (`task_date`)")
    task_text: str = Field(
        description=(
            "누적된 할 일 텍스트. 한 줄 형식: `[ISO시각] TASK: 내용`. (`task_text`)"
        )
    )


class EmotionAnalysisResponse(BaseModel):
    """감정 분석 응답."""

    user_id: str = Field(description="사용자 ID. (`user_id`)")
    period_type: str = Field(description="집계 기간 단위. day / week. (`period_type`)")
    period_key: str = Field(description="기간 키. day: YYYY-MM-DD / week: YYYY-WXX. (`period_key`)")
    summary: str = Field(description="해당 기간 행동·감정 한 줄 요약. (`summary`)")
    emotion_overview: str = Field(description="감정 흐름·반복·패턴 상세 분석. (`emotion_overview`)")
    actions: str | None = Field(default=None, description="추천 행동. week에서만 값이 있고 day는 null. (`actions`)")


class OrganizeJobCreate(BaseModel):
    """organize 잡 등록 요청."""

    interaction_date: str = Field(description="세션이 진행된 날짜. YYYY-MM-DD. (`interaction_date`)")
    transcript: str = Field(description="organize 대상 세션 원문 전체. (`transcript`)")


class OrganizeJobUpdate(BaseModel):
    """organize 잡 처리 결과 업데이트."""

    status: str = Field(description="처리 결과. done / failed 중 하나. (`status`)")
    error: str | None = Field(default=None, description="failed인 경우 오류 메시지. (`error`)")


class OrganizeJobResponse(BaseModel):
    """organize 잡 응답."""

    job_id: str = Field(description="잡 식별자(MongoDB ObjectId 문자열). (`job_id`)")
    user_id: str = Field(description="사용자 ID. (`user_id`)")
    interaction_date: str = Field(description="세션 날짜. YYYY-MM-DD. (`interaction_date`)")
    transcript: str = Field(description="세션 원문. (`transcript`)")
    status: str = Field(description="잡 상태. pending / done / failed. (`status`)")
    created_at: str = Field(description="등록 시각 ISO. (`created_at`)")
    updated_at: str = Field(description="갱신 시각 ISO. (`updated_at`)")
    error: str | None = Field(default=None, description="실패 시 오류 메시지. (`error`)")


class ContextResponse(BaseModel):
    """사용자 통합 컨텍스트 응답."""

    user: dict[str, Any] = Field(description="사용자 프로필 전체. (`user`)")
    recent_interactions: list[dict[str, Any]] = Field(
        description="최근 대화 기록 목록. `interaction_limit` 개수만큼 반환. (`recent_interactions`)"
    )
    recent_diaries: list[dict[str, Any]] = Field(
        description="최근 일기 목록. `diary_limit` 개수만큼 반환. (`recent_diaries`)"
    )
    recent_tasks: list[dict[str, Any]] = Field(
        description="최근 할 일 목록. `task_limit` 개수만큼 반환. (`recent_tasks`)"
    )
    recent_emotion_analyses: list[dict[str, Any]] = Field(
        description="최근 감정 분석 목록. `emotion_limit` 개수만큼 반환. (`recent_emotion_analyses`)"
    )
