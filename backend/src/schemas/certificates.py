from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

_TOKEN = r"^[A-Za-z0-9._-]+$"


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.tzinfo.utcoffset(value) is None:
        raise ValueError("Timestamps must include a time zone.")
    return value.astimezone(timezone.utc)


class EntryMark(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    number: str = Field(min_length=1, max_length=48, pattern=_TOKEN)
    entry_at: datetime

    @field_validator("entry_at")
    @classmethod
    def _normalize(cls, value):
        return _aware(value)


class ExitMark(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    stamp: str = Field(min_length=1, max_length=48, pattern=_TOKEN)
    exit_at: datetime

    @field_validator("exit_at")
    @classmethod
    def _normalize(cls, value):
        return _aware(value)


class SessionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=3, max_length=120, pattern=r"^[^/\\]+$")
    run_id: UUID
    entries: Annotated[list[EntryMark], Field(min_length=1, max_length=8)]
    exits: Annotated[list[ExitMark], Field(min_length=1, max_length=8)]


class TicketInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    number: str = Field(min_length=1, max_length=48, pattern=_TOKEN)
    stamp: str = Field(min_length=1, max_length=48, pattern=_TOKEN)
    ticket_ref: str | None = Field(default=None, min_length=1, max_length=120)


class SessionItem(BaseModel):
    id: UUID
    name: str
    run_id: UUID
    checksum: str
    created_at: datetime


class NumberDecision(BaseModel):
    number: str
    best_stamp: str | None
    best_share: float
    dwell_seconds: float | None
    qualified: bool


class SessionDetail(SessionItem):
    entries: list[dict]
    exits: list[dict]
    pins: list[dict]
    admissible_pairings: int
    numbers: list[NumberDecision]
    certificates: list[dict]


class CertificateView(BaseModel):
    certificate_number: str
    session_id: UUID
    number: str
    stamp: str
    dwell_seconds: float
    issued_share: float
    status: str
    issued_at: datetime
    voided_at: datetime | None = None
    void_reason: str | None = None


class CertificateRead(CertificateView):
    session_name: str
    current_share: float
    effective: bool
    voided_because: str | None = None


class CertificateListItem(CertificateView):
    status: str = Field(pattern=r"^(valid|voided)$")
