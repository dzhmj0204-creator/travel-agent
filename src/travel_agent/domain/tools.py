from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_core import to_jsonable_python


class ToolErrorCode(StrEnum):
    """工具失败的固定分类，便于统计与降级判断。"""

    TIMEOUT = "timeout"
    HTTP_ERROR = "http_error"
    INVALID_PARAMS = "invalid_params"
    EMPTY_RESULT = "empty_result"
    UNSUPPORTED = "unsupported"
    UNKNOWN = "unknown"


class ToolResult(BaseModel):
    """所有工具的统一返回信封。

    约定：
    - 工具内部捕获异常，永远返回 ToolResult，不向调用方抛出。
    - data 会在入口处转换为纯 JSON 结构，可直接写入 LangGraph Checkpoint。
    - 失败时允许携带部分 data，用于降级展示。
    """

    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1, description="工具名称")
    ok: bool = Field(description="是否成功")
    data: Any = Field(default=None, description="纯 JSON 载荷")
    error_code: ToolErrorCode | None = Field(default=None, description="失败分类")
    message: str | None = Field(default=None, description="人类可读说明")
    latency_ms: int = Field(default=0, ge=0, description="调用耗时（毫秒）")
    source: str | None = Field(default=None, description="数据来源")

    @field_validator("data", mode="before")
    @classmethod
    def _jsonify(cls, value: Any) -> Any:
        if value is None:
            return None
        return to_jsonable_python(value)

    @model_validator(mode="after")
    def _check_consistency(self) -> "ToolResult":
        if self.ok and self.error_code is not None:
            raise ValueError("成功结果不能带 error_code")
        if not self.ok and self.error_code is None:
            raise ValueError("失败结果必须带 error_code")
        return self

    @classmethod
    def success(
        cls,
        *,
        tool: str,
        data: Any,
        latency_ms: int = 0,
        source: str | None = None,
        message: str | None = None,
    ) -> "ToolResult":
        return cls(
            tool=tool,
            ok=True,
            data=data,
            message=message,
            latency_ms=latency_ms,
            source=source,
        )

    @classmethod
    def failure(
        cls,
        *,
        tool: str,
        error_code: ToolErrorCode,
        message: str,
        latency_ms: int = 0,
        data: Any = None,
        source: str | None = None,
    ) -> "ToolResult":
        return cls(
            tool=tool,
            ok=False,
            data=data,
            error_code=error_code,
            message=message,
            latency_ms=latency_ms,
            source=source,
        )
