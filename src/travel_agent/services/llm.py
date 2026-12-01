from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

import httpx

from travel_agent.config import CLOUD_LLM_PROVIDERS, Settings


class LLMError(RuntimeError):
    """Base class for model adapter failures."""


class LLMTransportError(LLMError):
    """The provider could not be reached or returned a non-success response."""


class LLMResponseError(LLMError):
    """The provider responded, but its content could not be parsed as JSON."""


class LLMConfigurationError(LLMError):
    """The provider is missing required configuration such as an API key."""


PROVIDER_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "moonshot": "https://api.moonshot.cn/v1",
    "dashscope": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
}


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


class OpenAICompatibleClient:
    """Minimal client for providers exposing the `/chat/completions` contract."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str,
        timeout_seconds: float = 180.0,
        json_mode: bool = True,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.json_mode = json_mode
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
        schema_hint = json.dumps(
            json_schema,
            ensure_ascii=False,
            separators=(",", ":"),
        )
        system_content = (
            f"{system_prompt}\n\n"
            "只输出一个合法的 JSON 对象，不要输出 Markdown 代码块或额外说明。"
            f"JSON Schema：{schema_hint}"
        )
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0,
            "stream": on_token is not None,
            "messages": [
                {"role": "system", "content": system_content},
                {"role": "user", "content": user_prompt},
            ],
        }
        if self.json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }

        if on_token is not None:
            content = self._stream_content(payload, headers, on_token)
        else:
            content = self._complete_content(payload, headers)

        parsed = _parse_json_object(content)
        if not isinstance(parsed, dict):
            raise LLMResponseError("模型 JSON 顶层必须是对象")
        return parsed

    def _complete_content(self, payload: dict[str, Any], headers: dict[str, str]) -> str:
        try:
            response = self._client.post(
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise LLMTransportError(f"调用云端模型超时：{exc}") from exc
        except httpx.HTTPStatusError as exc:
            raise _http_status_error(exc) from exc
        except httpx.RequestError as exc:
            raise LLMTransportError(f"无法连接云端模型：{exc}") from exc

        try:
            body = response.json()
        except ValueError as exc:
            raise LLMResponseError("云端模型外层响应不是 JSON") from exc
        return _extract_message_content(body)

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
                f"{self.base_url}/chat/completions",
                json=payload,
                headers=headers,
            ) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[len("data:") :].strip()
                    if not data or data == "[DONE]":
                        if data == "[DONE]":
                            break
                        continue
                    try:
                        part = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(part, dict):
                        continue
                    if part.get("error"):
                        raise LLMResponseError(
                            f"云端模型流式响应报错：{part['error']}"
                        )
                    delta = _extract_delta_content(part)
                    if not delta:
                        continue
                    chunks.append(delta)
                    try:
                        on_token(delta)
                    except Exception:
                        continue
        except httpx.TimeoutException as exc:
            raise LLMTransportError(f"调用云端模型超时：{exc}") from exc
        except httpx.HTTPStatusError as exc:
            raise _http_status_error(exc) from exc
        except httpx.RequestError as exc:
            raise LLMTransportError(f"无法连接云端模型：{exc}") from exc

        if not chunks:
            raise LLMResponseError("云端模型流式响应中没有文本内容")
        return "".join(chunks)


class UnavailableLLMClient:
    """Surface configuration mistakes as readable run failures instead of crashes."""

    def __init__(self, message: str) -> None:
        self.message = message

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any],
        on_token: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        raise LLMConfigurationError(self.message)


def _http_status_error(exc: httpx.HTTPStatusError) -> LLMTransportError:
    status = exc.response.status_code
    if status in (401, 403):
        return LLMTransportError(
            f"云端模型鉴权失败（HTTP {status}），请检查 LLM_API_KEY 与模型权限"
        )
    if status == 429:
        return LLMTransportError("云端模型限流或额度不足（HTTP 429）")
    return LLMTransportError(
        f"云端模型返回 HTTP {status}：{exc.response.text[:300]}"
    )


def _extract_message_content(body: Any) -> str:
    if not isinstance(body, dict):
        raise LLMResponseError("云端模型响应顶层不是 JSON 对象")
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise LLMResponseError("云端模型响应中缺少 choices")
    first = choices[0]
    message = first.get("message") if isinstance(first, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        texts = [
            part.get("text")
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ]
        if texts:
            return "".join(texts)
    raise LLMResponseError("云端模型响应中缺少 message.content")


def _extract_delta_content(part: dict[str, Any]) -> str:
    choices = part.get("choices")
    if not isinstance(choices, list) or not choices:
        return ""
    first = choices[0]
    delta = first.get("delta") if isinstance(first, dict) else None
    content = delta.get("content") if isinstance(delta, dict) else None
    return content if isinstance(content, str) else ""


def _parse_json_object(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1 :]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3].rstrip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            raise LLMResponseError(f"模型内容不是合法 JSON：{content[:300]}")
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise LLMResponseError(
                f"模型内容不是合法 JSON：{content[:300]}"
            ) from exc
    if not isinstance(parsed, dict):
        raise LLMResponseError("模型 JSON 顶层必须是对象")
    return parsed


def create_llm_client(settings: Settings) -> LLMClient:
    provider = settings.llm_provider_name
    if provider == "ollama":
        return OllamaClient(
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
            api_key=settings.llm_api_key,
        )
    if provider not in CLOUD_LLM_PROVIDERS:
        raise LLMConfigurationError(
            f"不支持的 LLM_PROVIDER={settings.llm_provider!r}"
        )
    if provider == "openai_compatible" and not settings.llm_base_url.strip():
        raise LLMConfigurationError(
            "LLM_PROVIDER=openai_compatible 时必须设置 LLM_BASE_URL"
        )
    api_key = (settings.llm_api_key or "").strip()
    if not api_key:
        raise LLMConfigurationError("云端模型缺少 LLM_API_KEY")
    base_url = settings.llm_base_url.strip()
    if not base_url or base_url == "http://127.0.0.1:11434":
        base_url = PROVIDER_BASE_URLS[provider]
    return OpenAICompatibleClient(
        base_url=base_url,
        model=settings.llm_model,
        api_key=api_key,
        timeout_seconds=settings.llm_timeout_seconds,
        json_mode=settings.llm_json_mode,
    )
