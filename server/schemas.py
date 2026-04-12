from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel
from pydantic import Field


class UserProfileCreate(BaseModel):
    user_name: str = Field(
        description="Display name for the user profile.",
        examples=["Kim Minsoo"],
    )
    age: int | None = Field(
        default=None,
        ge=0,
        description="Age of the user, if known.",
        examples=[30],
    )
    birth_date: date | None = Field(
        default=None,
        description="Birth date in YYYY-MM-DD format.",
        examples=["1995-01-01"],
    )
    persona: str | None = Field(
        default=None,
        description="Preferred response style or persona instructions for the assistant.",
        examples=["Speak casually like a close friend."],
    )
    robot_name: str | None = Field(
        default=None,
        description="Name that the user calls the robot.",
        examples=["Jinseok"],
    )
    job: str | None = Field(
        default=None,
        description="Occupation or role of the user.",
        examples=["Student"],
    )
    living_info: str | None = Field(
        default=None,
        description="Short living situation summary.",
        examples=["University student living with family."],
    )
    location: str | None = Field(
        default=None,
        description="Primary living area or city.",
        examples=["Ansan, Gyeonggi-do"],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "user_name": "Kim Minsoo",
                "age": 30,
                "birth_date": "1995-01-01",
                "persona": "Speak casually like a close friend.",
                "robot_name": "Jinseok",
                "job": "Office worker",
                "living_info": "Lives alone in Seoul.",
                "location": "Seoul",
            }
        }
    }


class TextIngestCreate(BaseModel):
    interaction_date: date | None = Field(
        default=None,
        description="Target date for storing the conversation log. Defaults to today's date.",
        examples=["2026-04-08"],
    )
    raw_text: str = Field(
        description="Raw transcript text spoken by the user. Text is appended into the same daily document.",
        examples=["I need to call my mom at 7 PM today."],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "interaction_date": "2026-04-08",
                "raw_text": "I need to call my mom at 7 PM today.",
            }
        }
    }


class TaskCreate(BaseModel):
    task_date: date | None = Field(
        default=None,
        description="Target date for storing the task. Defaults to today's date.",
        examples=["2026-04-08"],
    )
    task_text: str = Field(
        description="Task text to append into the same daily task document.",
        examples=["Call mom at 7 PM."],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "task_date": "2026-04-08",
                "task_text": "Call mom at 7 PM.",
            }
        }
    }


class DiaryCreate(BaseModel):
    diary_date: date | None = Field(
        default=None,
        description="Target date for storing the diary entry. Defaults to today's date.",
        examples=["2026-04-08"],
    )
    diary_text: str = Field(
        description="Diary text to append into the same daily diary document.",
        examples=["Today was tiring, but I felt better after resting at home."],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "diary_date": "2026-04-08",
                "diary_text": "Today was tiring, but I felt better after resting at home.",
            }
        }
    }


class EmotionAnalysisCreate(BaseModel):
    period_type: Literal["day", "week", "month"] = Field(
        description="Aggregation period for this emotion analysis.",
        examples=["day"],
    )
    period_key: str = Field(
        description="Identifier for the period, for example 2026-04-11, 2026-W15, or 2026-04.",
        examples=["2026-04-11"],
    )
    emotion_result: str = Field(
        description="Primary emotion result for the period.",
        examples=["fatigue"],
    )
    emotion_reason: str = Field(
        description="Short explanation for the selected emotion result.",
        examples=["The user repeatedly mentioned feeling tired and overwhelmed."],
    )

    model_config = {
        "json_schema_extra": {
            "example": {
                "period_type": "day",
                "period_key": "2026-04-11",
                "emotion_result": "fatigue",
                "emotion_reason": "The user repeatedly mentioned feeling tired and overwhelmed.",
            }
        }
    }
