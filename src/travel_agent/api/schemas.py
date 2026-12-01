from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CreateTripRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)


class SendMessageRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)


class TripCreatedResponse(BaseModel):
    trip_id: str
    run_id: str
    status: str = "running"


class TripListItem(BaseModel):
    trip_id: str
    title: str
    status: str
    plan_version: int
    request: dict[str, Any] | None = None
    updated_at: datetime


class PlanVersionItem(BaseModel):
    version: int
    status: str
    changed_days: list[int] = Field(default_factory=list)
    created_at: datetime


class HealthResponse(BaseModel):
    status: str
    database: str
    checkpoint: str
    llm_configured: bool
    auth: str = "unknown"
    tls: str = "unknown"
    llm: str = "unknown"
    llm_label: str = ""
