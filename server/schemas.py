from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class UserProfileCreate(BaseModel):
    user_name: str
    age: int | None = Field(default=None, ge=0)
    birth_date: date | None = None
    persona: str | None = None
    robot_name: str | None = None
    job: str | None = None
    living_info: str | None = None
    location: str | None = None

class TextIngestCreate(BaseModel):
    interaction_date: date | None = None
    raw_text: str


class TaskCreate(BaseModel):
    task_date: date | None = None
    task_text: str


class DiaryCreate(BaseModel):
    diary_date: date | None = None
    diary_text: str
