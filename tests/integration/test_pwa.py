from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from travel_agent.api.app import create_app
from travel_agent.config import Settings
from travel_agent.services.auth import hash_password
from travel_agent.services.store import InMemoryTripStore


PASSWORD = "correct horse battery"
HASH = hash_password(PASSWORD)


def _settings(**overrides) -> Settings:
    values = {
        "auth_enabled": True,
        "auth_username": "alice",
        "auth_password_hash": HASH,
        "session_secret": "s" * 48,
        "session_cookie_name": "travel_session",
        "https_enabled": False,
    }
    values.update(overrides)
    return Settings(**values)


def _app(**overrides):
    def factory(sink, metrics):
        return None

    return create_app(
        settings=_settings(**overrides),
        store=InMemoryTripStore(),
        graph_factory=factory,
    )


def test_manifest_and_service_worker_are_public() -> None:
    settings = _settings()
    with TestClient(_app()) as client:
        manifest_response = client.get("/manifest.webmanifest")
        worker_response = client.get("/sw.js")
        offline_response = client.get("/static/offline.html")
        icon_response = client.get("/static/assets/icons/icon-192.png")

    assert manifest_response.status_code == 200
    assert manifest_response.headers["content-type"].startswith(
        "application/manifest+json"
    )
    manifest = json.loads(manifest_response.text)
    assert manifest["start_url"] == "/"
    assert manifest["scope"] == "/"
    assert manifest["display"] == "standalone"
    assert {icon["sizes"] for icon in manifest["icons"]} == {"192x192", "512x512"}
    for icon in manifest["icons"]:
        icon_path = settings.web_dir / icon["src"].removeprefix("/static/")
        assert icon_path.is_file(), icon_path

    assert worker_response.status_code == 200
    assert worker_response.headers["content-type"].startswith(
        "application/javascript"
    )
    assert worker_response.headers["service-worker-allowed"] == "/"
    assert worker_response.headers["cache-control"] == "no-cache"
    assert "/static/offline.html" in worker_response.text

    assert offline_response.status_code == 200
    assert icon_response.status_code == 200
    assert icon_response.headers["content-type"].startswith("image/png")


def test_pages_reference_manifest_and_allow_worker_scripts() -> None:
    with TestClient(_app()) as client:
        index = client.get("/")
        login = client.get("/login")

    assert index.status_code == 200
    assert login.status_code == 200
    for response in (index, login):
        assert 'rel="manifest" href="/manifest.webmanifest"' in response.text
        assert "/static/assets/icons/apple-touch-icon.png" in response.text
    assert "worker-src 'self'" in index.headers["content-security-policy"]


def test_secure_cookie_can_be_enabled_behind_tls_proxy() -> None:
    with TestClient(_app(session_cookie_secure=True)) as client:
        response = client.post(
            "/auth/login",
            json={"username": "alice", "password": PASSWORD},
        )

    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert "secure" in cookie
    assert "httponly" in cookie


def test_web_assets_exist_for_pwa() -> None:
    web_dir = Path(__file__).resolve().parents[2] / "web"
    for relative in (
        "manifest.webmanifest",
        "sw.js",
        "offline.html",
        "assets/icons/icon-192.png",
        "assets/icons/icon-512.png",
        "assets/icons/icon-maskable-512.png",
        "assets/icons/apple-touch-icon.png",
    ):
        assert (web_dir / relative).is_file(), relative
