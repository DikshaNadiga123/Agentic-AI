from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator


LogType = Literal["WATER", "SLEEP", "SYMPTOM", "MOOD"]


class UserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str


class MessageCreate(BaseModel):
    message: str = Field(min_length=1, max_length=2000)


class ExtractedItem(BaseModel):
    type: LogType
    value_low: float | None = None
    value_high: float | None = None
    unit: str | None = None
    label: str | None = None
    severity: Literal["mild", "moderate", "severe"] | None = None
    day: Literal["today", "yesterday"] = "today"
    negated: bool = False
    evidence: str = ""


class ExtractionResult(BaseModel):
    interpretation: str = ""
    items: list[ExtractedItem] = Field(default_factory=list)


class LogEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    date: date
    type: LogType
    value: float | str
    unit: str | None
    original_message: str
    created_at: datetime

    @field_validator("value", mode="before")
    @classmethod
    def parse_value_by_log_type(cls, value: object, info: ValidationInfo) -> float | str:
        if info.data.get("type") in {"WATER", "SLEEP"}:
            return float(value)
        return str(value)


class RejectedItem(BaseModel):
    type: LogType
    evidence: str
    reason: str


class MessageResponse(BaseModel):
    saved: list[LogEntryRead]
    rejected: list[RejectedItem]
    reply_text: str


class LogTotals(BaseModel):
    water_glasses: float = 0
    sleep_hours: float | None = None


class DayLogsResponse(BaseModel):
    date: date
    entries: list[LogEntryRead]
    totals: LogTotals


class SummaryResponse(BaseModel):
    week_start: date
    summary: str
