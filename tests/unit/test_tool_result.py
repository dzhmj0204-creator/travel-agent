from datetime import date

import pytest
from pydantic import BaseModel, ValidationError

from travel_agent.domain.tools import ToolErrorCode, ToolResult


class _Payload(BaseModel):
    day: date


def test_success_has_no_error_code() -> None:
    result = ToolResult.success(tool="weather", data={"days": 3}, latency_ms=12)

    assert result.ok is True
    assert result.error_code is None
    assert result.latency_ms == 12


def test_success_rejects_error_code() -> None:
    with pytest.raises(ValidationError):
        ToolResult(tool="weather", ok=True, error_code=ToolErrorCode.TIMEOUT)


def test_failure_requires_error_code() -> None:
    with pytest.raises(ValidationError):
        ToolResult(tool="weather", ok=False, message="boom")


def test_failure_constructor_sets_code() -> None:
    result = ToolResult.failure(
        tool="weather",
        error_code=ToolErrorCode.HTTP_ERROR,
        message="500",
    )

    assert result.ok is False
    assert result.error_code == ToolErrorCode.HTTP_ERROR


def test_data_is_converted_to_plain_json() -> None:
    result = ToolResult.success(
        tool="weather",
        data=[_Payload(day=date(2026, 12, 1))],
    )

    assert result.data == [{"day": "2026-12-01"}]
    assert isinstance(result.data[0]["day"], str)


def test_negative_latency_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ToolResult.success(tool="weather", data=None, latency_ms=-1)
