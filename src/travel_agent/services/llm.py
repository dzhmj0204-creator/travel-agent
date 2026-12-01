from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

import httpx

from travel_agent.config import Settings


class LLMError(RuntimeError):
    """Base class for model adapter failures."""


class LLMTransportError(LLMError):
    """The provider could not be reached or returned a non-success response."""


class LLMResponseError(LLMError):
    """The provider responded, but its content could not be parsed as JSON."""


@runtime_checkable
class LLMClient(Protocol):
    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        on_token: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Return a JSON object constrained by the supplied schema."""


class OllamaClient:
    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        timeout_seconds: float = 180.0,
        api_key: str | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=timeout_seconds)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        on_token: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "model": self.model,
            "stream": on_token is not None,
            "think": False,
            "format": json_schema,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "options": {"temperature": 0},
        }
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        if on_token is not None:
            content = self._stream_content(payload, headers, on_token)
        else:
            content = self._complete_content(payload, headers)

        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as exc:
            raise LLMResponseError(f"模型内容不是合法 JSON：{content[:300]}") from exc

        if not isinstance(parsed, dict):
            raise LLMResponseError("模型 JSON 顶层必须是对象")
        return parsed

    def _complete_content(self, payload: dict[str, Any], headers: dict[str, str]) -> str:
        try:
            response = self._client.post(
                f"{self.base_url}/api/chat",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LLMTransportError(f"调用 Ollama 超时：{exc}") from exc
        except httpx.RequestError as exc:
            raise LLMTransportError(f"无法连接 Ollama：{exc}") from exc
        except httpx.HTTPStatusError as exc:
            raise LLMTransportError(
                f"Ollama 返回 HTTP {exc.response.status_code}：{exc.response.text[:300]}"
            ) from exc

        try:
            body = response.json()
        except ValueError as exc:
            raise LLMResponseError("Ollama 返回的外层响应不是 JSON") from exc

        message = body.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise LLMResponseError("Ollama 响应中缺少 message.content")
        return content

    def _stream_content(
        self,
        payload: dict[str, Any],
        headers: dict[str, str],
        on_token: Callable[[str], None],
    ) -> str:
        chunks: list[str] = []
        try:
            with self._client.stream(
                "POST",
                f"{self.base_url}/api/chat",
                json=payload,
                headers=headers,
            ) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line:
                        continue
                    try:
                        part = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(part, dict):
                        continue
                    if part.get("error"):
                        raise LLMResponseError(
                            f"Ollama 流式响应报错：{part['error']}"
                        )
                    message = part.get("message")
                    delta = (
                        message.get("content")
                        if isinstance(message, dict)
                        else None
                    )
                    if not isinstance(delta, str) or not delta:
                        continue
                    chunks.append(delta)
                    try:
                        on_token(delta)
                    except Exception:
                        continue
        except httpx.TimeoutException as exc:
            raise LLMTransportError(f"调用 Ollama 超时：{exc}") from exc
        except httpx.HTTPStatusError as exc:
            raise LLMTransportError(
                f"Ollama 返回 HTTP {exc.response.status_code}："
                f"{exc.response.text[:300]}"
            ) from exc
        except httpx.RequestError as exc:
            raise LLMTransportError(f"无法连接 Ollama：{exc}") from exc

        if not chunks:
            raise LLMResponseError("Ollama 流式响应中没有文本内容")
        return "".join(chunks)


def create_llm_client(settings: Settings) -> LLMClient:
    provider = settings.llm_provider.strip().lower()
    if provider != "ollama":
        raise ValueError(
            f"第一阶段仅实现 ollama，当前 LLM_PROVIDER={settings.llm_provider!r}"
        )
    return OllamaClient(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        timeout_seconds=settings.llm_timeout_seconds,
        api_key=settings.llm_api_key,
    )
