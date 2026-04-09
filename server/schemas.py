from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class UserProfileCreate(BaseModel):
    user_name: str = Field(
        description="사용자 이름입니다. Swagger에서 직접 테스트할 때 구분 가능한 이름을 넣으면 됩니다.",
        examples=["김영희"],
    )
    age: int | None = Field(
        default=None,
        ge=0,
        description="사용자 나이입니다. 모르면 비워둘 수 있습니다.",
        examples=[30],
    )
    birth_date: date | None = Field(
        default=None,
        description="사용자 생년월일입니다. YYYY-MM-DD 형식으로 입력합니다.",
        examples=["1995-01-01"],
    )
    persona: str | None = Field(
        default=None,
        description="사용자의 성향이나 말투 같은 메모입니다.",
        examples=["차분하고 다정한 말투를 선호함"],
    )
    robot_name: str | None = Field(
        default=None,
        description="사용자가 부르는 로봇 이름입니다.",
        examples=["마음이"],
    )
    job: str | None = Field(
        default=None,
        description="사용자의 직업 또는 역할입니다.",
        examples=["회사원"],
    )
    living_info: str | None = Field(
        default=None,
        description="동거 여부, 가족 구성 등 생활 정보입니다.",
        examples=["1인 가구"],
    )
    location: str | None = Field(
        default=None,
        description="사용자가 주로 생활하는 지역입니다.",
        examples=["서울"],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "user_name": "김영희",
                "age": 30,
                "birth_date": "1995-01-01",
                "persona": "차분하고 다정한 말투를 선호함",
                "robot_name": "마음이",
                "job": "회사원",
                "living_info": "1인 가구",
                "location": "서울",
            }
        }
    }

class TextIngestCreate(BaseModel):
    interaction_date: date | None = Field(
        default=None,
        description="대화를 저장할 날짜입니다. 비우면 서버 기준 오늘 날짜로 저장됩니다.",
        examples=["2026-04-08"],
    )
    raw_text: str = Field(
        description="사용자가 실제로 말한 원문 텍스트입니다. 같은 날짜 문서에 누적 저장됩니다.",
        examples=["오늘 저녁 7시에 엄마에게 전화해야 해."],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "interaction_date": "2026-04-08",
                "raw_text": "오늘 저녁 7시에 엄마에게 전화해야 해.",
            }
        }
    }


class TaskCreate(BaseModel):
    task_date: date | None = Field(
        default=None,
        description="할 일을 저장할 날짜입니다. 비우면 서버 기준 오늘 날짜를 사용합니다.",
        examples=["2026-04-08"],
    )
    task_text: str = Field(
        description="그날의 할 일 원문입니다. 같은 날짜 문서에 이어붙여 저장됩니다.",
        examples=["저녁 7시에 엄마에게 전화하기"],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "task_date": "2026-04-08",
                "task_text": "저녁 7시에 엄마에게 전화하기",
            }
        }
    }


class DiaryCreate(BaseModel):
    diary_date: date | None = Field(
        default=None,
        description="일기를 저장할 날짜입니다. 비우면 서버 기준 오늘 날짜를 사용합니다.",
        examples=["2026-04-08"],
    )
    diary_text: str = Field(
        description="그날의 일기 원문입니다. 같은 날짜 문서에 이어붙여 저장됩니다.",
        examples=["오늘은 회의가 길었지만 퇴근 후 산책해서 기분이 나아졌다."],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "diary_date": "2026-04-08",
                "diary_text": "오늘은 회의가 길었지만 퇴근 후 산책해서 기분이 나아졌다.",
            }
        }
    }
