from __future__ import annotations

from fastapi.testclient import TestClient

from travel_agent.api.app import create_app
from travel_agent.config import Settings
from travel_agent.services.store import InMemoryTripStore


def test_health_reports_missing_cloud_key_without_crashing() -> None:
    app = create_app(
        settings=Settings(
            auth_enabled=False,
            llm_provider="deepseek",
            llm_api_key="",
            llm_base_url="",
            llm_model="deepseek-chat",
            https_enabled=False,
        ),
        store=InMemoryTripStore(),
        checkpointer=object(),
    )
    with TestClient(app) as client:
        body = client.get("/health").json()
    assert body["status"] == "degraded"
    assert body["llm_configured"] is False
    assert body["llm"].startswith("error:")
    assert body["llm_label"] == "deepseek:deepseek-chat"
    assert body["auth"] == "disabled"
    assert body["tls"] == "disabled"
