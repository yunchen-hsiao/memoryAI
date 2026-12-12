"""Request models and input validators."""

from __future__ import annotations

from datetime import date as Date, time as Time
from typing import Literal, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator, model_validator

ResponseMode = Literal["companion", "analysis", "strategy", "memory"]
CHAT_RESPONSE_MODES = {"companion", "analysis", "strategy", "memory"}
CHAT_FEEDBACK_TYPES = {"liked", "too_neutral", "too_speculative", "wrong_memory"}


def normalize_date_value(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a valid ISO date")
    parts = value.strip().replace("/", "-").split("-")
    if len(parts) != 3:
        raise ValueError(f"{field_name} must use YYYY-MM-DD format")
    try:
        parsed = Date(int(parts[0]), int(parts[1]), int(parts[2]))
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field_name} must be a valid calendar date") from error
    return parsed.isoformat()


def validate_time_value(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    try:
        Time.fromisoformat(value)
    except ValueError as error:
        raise ValueError("diary_time must use HH:MM or HH:MM:SS format") from error
    return value


def validate_timezone_value(value: str | None) -> str | None:
    if value is None or value == "":
        return None
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        # Windows may lack system tzdata; pytz provides the same IANA names.
        import pytz

        try:
            pytz.timezone(value)
        except pytz.UnknownTimeZoneError as error:
            raise ValueError("timezone must be a valid IANA timezone") from error
    return value


def validate_keywords_value(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    if len(value) > 30:
        raise ValueError("keywords cannot contain more than 30 items")
    for keyword in value:
        if not isinstance(keyword, str) or not keyword.strip():
            raise ValueError("keywords must contain non-empty strings")
        if len(keyword.strip()) > 100:
            raise ValueError("each keyword must be at most 100 characters")
    return [keyword.strip() for keyword in value]


class ChatScope(BaseModel):
    """NotebookLM-style source selection: limit answers to these people / dates."""
    people: list[str] = Field(default_factory=list, max_length=10)
    date_from: Optional[str] = None
    date_to: Optional[str] = None

    @field_validator("date_from", "date_to")
    @classmethod
    def validate_dates(cls, value: str | None) -> str | None:
        return normalize_date_value(value, "scope date") if value else None

    @field_validator("people")
    @classmethod
    def validate_people(cls, value: list[str]) -> list[str]:
        return [p.strip()[:50] for p in value if isinstance(p, str) and p.strip()]

    @model_validator(mode="after")
    def check_order(self):
        if self.date_from and self.date_to and self.date_from > self.date_to:
            self.date_from, self.date_to = self.date_to, self.date_from
        return self

    def is_active(self) -> bool:
        return bool(self.people or self.date_from or self.date_to)


class ChatRequest(BaseModel):
    message: str = Field(default="", max_length=12_000)
    history: list[dict] = Field(default_factory=list, max_length=30)
    response_mode: ResponseMode = "analysis"
    scope: Optional[ChatScope] = None
    timezone: Optional[str] = Field(default=None, max_length=64)

    @field_validator("history")
    @classmethod
    def validate_history(cls, value: list[dict]) -> list[dict]:
        for item in value:
            if not isinstance(item, dict) or not isinstance(item.get("content"), str):
                raise ValueError("history items must contain string content")
            if len(item["content"]) > 12_000:
                raise ValueError("each history message must be at most 12000 characters")
        return value

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, value: str | None) -> str | None:
        try:
            return validate_timezone_value(value)
        except ValueError:
            return None  # a bad browser timezone should not block chatting


class ChatFeedbackRequest(BaseModel):
    feedback_type: Literal["liked", "too_neutral", "too_speculative", "wrong_memory"]
    response_mode: ResponseMode = "analysis"


class ContextApplyRequest(BaseModel):
    context_update: str = Field(..., min_length=1, max_length=2_000)


class _MemoryValidators(BaseModel):
    @field_validator("diary_time", check_fields=False)
    @classmethod
    def _time(cls, value):
        return validate_time_value(value)

    @field_validator("timezone", check_fields=False)
    @classmethod
    def _tz(cls, value):
        return validate_timezone_value(value)


class MemoryUpdate(_MemoryValidators):
    diary_date: Optional[str] = Field(default=None, max_length=10)
    diary_time: Optional[str] = Field(default=None, max_length=8)
    timezone: Optional[str] = Field(default=None, max_length=64)
    topic: Optional[str] = Field(default=None, max_length=200)
    summary: Optional[str] = Field(default=None, max_length=3_000)
    emotion_score: Optional[int] = Field(default=None, ge=0, le=100)
    keywords: Optional[list[str]] = Field(default=None, max_length=30)
    original_text: Optional[str] = Field(default=None, max_length=20_000)
    content: Optional[str] = Field(default=None, max_length=20_000)
    importance_weight: Optional[int] = Field(default=None, ge=1, le=5)

    @field_validator("diary_date")
    @classmethod
    def validate_diary_date(cls, value: str | None) -> str | None:
        return normalize_date_value(value, "diary_date") if value is not None else None

    @field_validator("keywords")
    @classmethod
    def validate_keywords(cls, value: list[str] | None) -> list[str] | None:
        return validate_keywords_value(value)


class MemoryCreate(_MemoryValidators):
    diary_date: str = Field(..., max_length=10)
    diary_time: Optional[str] = Field(default=None, max_length=8)
    timezone: Optional[str] = Field(default=None, max_length=64)
    topic: str = Field(..., min_length=1, max_length=200)
    summary: str = Field(..., min_length=1, max_length=3_000)
    emotion_score: int = Field(..., ge=0, le=100)
    keywords: list[str] = Field(default_factory=list, max_length=30)
    original_text: Optional[str] = Field(default="", max_length=20_000)
    content: Optional[str] = Field(default="", max_length=20_000)
    importance_weight: Optional[int] = Field(default=3, ge=1, le=5)

    @field_validator("diary_date")
    @classmethod
    def validate_diary_date(cls, value: str) -> str:
        return normalize_date_value(value, "diary_date")

    @field_validator("keywords")
    @classmethod
    def validate_keywords(cls, value: list[str]) -> list[str]:
        return validate_keywords_value(value) or []


class ImportSingleRequest(BaseModel):
    date_str: str = Field(..., max_length=10)
    content: str = Field(..., min_length=1, max_length=100_000)

    @field_validator("date_str")
    @classmethod
    def validate_date_str(cls, value: str) -> str:
        return normalize_date_value(value, "date_str")
