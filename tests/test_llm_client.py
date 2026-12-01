import json

import httpx
import pytest

from travel_agent.services.llm import (
    LLMResponseError,
    LLMTransportError,
    OllamaClient,
)


def test_ollama_request_contract() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        captured["authorization"] = request.headers.get("authorization")
        return httpx.Response(
            200,
            json={"message": {"content": json.dumps({"city": "杭州"})}},
        )

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = OllamaClient(
        base_url="http://localhost:11434",
        model="qwen3:8b",
        api_key="local-key",
        http_client=http_client,
    )
    schema = {"type": "object", "properties": {"city": {"type": "string"}}}

    result = client.generate_json(
        system_prompt="system",
        user_prompt="user",
        json_schema=schema,
    )
    http_client.close()

    body = captured["body"]
    assert result == {"city": "杭州"}
    assert captured["url"] == "http://localhost:11434/api/chat"
    assert captured["authorization"] == "Bearer local-key"
    assert body["model"] == "qwen3:8b"
    assert body["stream"] is False
    assert body["think"] is False
    assert body["format"] == schema
    assert body["options"] == {"temperature": 0}
    assert body["messages"][0]["role"] == "system"


def test_non_json_model_content_raises_response_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": "not json"}})

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = OllamaClient(
        base_url="http://localhost:11434",
        model="qwen3:8b",
        http_client=http_client,
    )

    with pytest.raises(LLMResponseError):
        client.generate_json(
            system_prompt="system",
            user_prompt="user",
            json_schema={"type": "object"},
        )
    http_client.close()


def test_http_failure_raises_transport_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="server error")

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = OllamaClient(
        base_url="http://localhost:11434",
        model="qwen3:8b",
        http_client=http_client,
    )

    with pytest.raises(LLMTransportError):
        client.generate_json(
            system_prompt="system",
            user_prompt="user",
            json_schema={"type": "object"},
        )
    http_client.close()


def test_connection_error_raises_transport_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = OllamaClient(
        base_url="http://localhost:11434",
        model="qwen3:8b",
        http_client=http_client,
    )

    with pytest.raises(LLMTransportError):
        client.generate_json(
            system_prompt="system",
            user_prompt="user",
            json_schema={"type": "object"},
        )
    http_client.close()
