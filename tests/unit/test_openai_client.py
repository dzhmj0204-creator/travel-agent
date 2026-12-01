from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from travel_agent.config import Settings
from travel_agent.services.llm import (
    LLMConfigurationError,
    LLMResponseError,
    LLMTransportError,
    OllamaClient,
    OpenAICompatibleClient,
    create_llm_client,
)


SCHEMA = {
    "type": "object",
    "properties": {"ok": {"type": "boolean"}},
    "required": ["ok"],
}


def _client(handler: Any) -> tuple[OpenAICompatibleClient, httpx.Client]:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    client = OpenAICompatibleClient(
        base_url="https://models.example/v1",
        model="test-model",
        api_key="secret-key",
        http_client=http,
    )
    return client, http


def test_openai_compatible_non_stream_request_contract() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("authorization")
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"ok": true}'}}]},
        )

    client, http = _client(handler)
    try:
        result = client.generate_json(
            system_prompt="Be terse.",
            user_prompt="ping",
            json_schema=SCHEMA,
        )
    finally:
        http.close()

    assert result == {"ok": True}
    assert captured["url"] == "https://models.example/v1/chat/completions"
    assert captured["auth"] == "Bearer secret-key"
    body = captured["body"]
    assert body["model"] == "test-model"
    assert body["response_format"] == {"type": "json_object"}
    assert body["stream"] is False
    assert "JSON Schema" in body["messages"][0]["content"]


def test_openai_compatible_accepts_code_fenced_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": '```json\n{"ok": true}\n```'}}
                ]
            },
        )

    client, http = _client(handler)
    try:
        assert client.generate_json(
            system_prompt="x",
            user_prompt="y",
            json_schema=SCHEMA,
        ) == {"ok": True}
    finally:
        http.close()


def test_openai_compatible_streams_deltas() -> None:
    chunks = [
        {"choices": [{"delta": {"content": '{"ok":'}}]},
        {"choices": [{"delta": {"content": " true}"}}]},
    ]
    payload = "".join(f"data: {json.dumps(item)}\n\n" for item in chunks)
    payload += "data: [DONE]\n\n"

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["stream"] is True
        return httpx.Response(200, text=payload)

    client, http = _client(handler)
    tokens: list[str] = []
    try:
        result = client.generate_json(
            system_prompt="x",
            user_prompt="y",
            json_schema=SCHEMA,
            on_token=tokens.append,
        )
    finally:
        http.close()

    assert result == {"ok": True}
    assert tokens == ['{"ok":', " true}"]


def test_openai_compatible_maps_auth_failure_without_leaking_body() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    client, http = _client(handler)
    try:
        with pytest.raises(LLMTransportError) as excinfo:
            client.generate_json(
                system_prompt="x",
                user_prompt="y",
                json_schema=SCHEMA,
            )
    finally:
        http.close()
    assert "鉴权失败" in str(excinfo.value)


def test_openai_compatible_rejects_missing_content() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {}}]})

    client, http = _client(handler)
    try:
        with pytest.raises(LLMResponseError):
            client.generate_json(
                system_prompt="x",
                user_prompt="y",
                json_schema=SCHEMA,
            )
    finally:
        http.close()


def test_create_llm_client_dispatch_and_presets() -> None:
    ollama = create_llm_client(
        Settings(llm_provider="ollama", llm_base_url="http://127.0.0.1:11434")
    )
    assert isinstance(ollama, OllamaClient)
    ollama.close()

    cloud = create_llm_client(
        Settings(
            llm_provider="deepseek",
            llm_api_key="key",
            llm_base_url="",
            llm_model="deepseek-chat",
        )
    )
    try:
        assert isinstance(cloud, OpenAICompatibleClient)
        assert cloud.base_url == "https://api.deepseek.com/v1"
    finally:
        cloud.close()


def test_create_llm_client_rejects_incomplete_cloud_config() -> None:
    with pytest.raises(LLMConfigurationError):
        create_llm_client(
            Settings(llm_provider="deepseek", llm_api_key="", llm_base_url="")
        )
    with pytest.raises(LLMConfigurationError):
        create_llm_client(
            Settings(
                llm_provider="openai_compatible",
                llm_api_key="key",
                llm_base_url="",
            )
        )
    with pytest.raises(LLMConfigurationError):
        create_llm_client(Settings(llm_provider="unknown-provider"))
