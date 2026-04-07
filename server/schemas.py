from __future__ import annotations

from datetime import date, datetime

from pydantic import BaseModel, Field


class UserPreferences(BaseModel):
    language: str = "ko"
    tone: str = "friendly"
    response_style: str | None = None


class UserProfileCreate(BaseModel):
    name: str
    age: int | None = Field(default=None, ge=0)
    job: str | None = None
    persona: str | None = None
    living_status: str | None = None
    birth_date: date | None = None
    notes: list[str] = Field(default_factory=list)
    pinned_facts: list[str] = Field(default_factory=list)
    preferences: UserPreferences = Field(default_factory=UserPreferences)


class InteractionCreate(BaseModel):
    session_id: str | None = None
    user_message: str
    assistant_message: str = ""
    source: str = "manual"
    tags: list[str] = Field(default_factory=list)
    created_at: datetime | None = None


class TextIngestCreate(BaseModel):
    session_id: str | None = None
    raw_text: str
    source: str = "manual_text"
    tags: list[str] = Field(default_factory=list)
    created_at: datetime | None = None


class MemorySummaryCreate(BaseModel):
    source_interaction_ids: list[str] = Field(default_factory=list)
    summary: str
    facts: list[str] = Field(default_factory=list)
    tasks: list[str] = Field(default_factory=list)
    created_at: datetime | None = None


class TaskCreate(BaseModel):
    title: str
    detail: str | None = None
    status: str = "pending"
    due_date: date | None = None
    source_interaction_ids: list[str] = Field(default_factory=list)
    source_summary_id: str | None = None
    created_at: datetime | None = None
