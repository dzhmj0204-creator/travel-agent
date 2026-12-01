from __future__ import annotations

import pytest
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


def test_unauthenticated_routes_are_blocked() -> None:
    with TestClient(_app()) as client:
        index = client.get("/", follow_redirects=False)
        assert index.status_code == 303
        assert index.headers["location"].startswith("/login?next=")

        for path in ("/trips", "/docs", "/openapi.json"):
            response = client.get(path)
            assert response.status_code == 401
            assert response.json()["code"] == "UNAUTHORIZED"

        assert client.get("/login").status_code == 200
        assert client.get("/static/styles.css").status_code == 200
        assert client.get("/health").status_code == 200


def test_login_logout_roundtrip_with_json() -> None:
    with TestClient(_app()) as client:
        wrong = client.post(
            "/auth/login",
            json={"username": "alice", "password": "wrong"},
        )
        assert wrong.status_code == 401

        ok = client.post(
            "/auth/login",
            json={
                "username": "alice",
                "password": PASSWORD,
                "next": "/trips",
            },
        )
        assert ok.status_code == 200
        assert ok.json() == {"ok": True, "next": "/trips"}
        assert "httponly" in ok.headers["set-cookie"]
        assert client.get("/trips").status_code == 200
        assert client.get("/").status_code == 200

        logout = client.post("/auth/logout")
        assert logout.status_code == 204
        assert client.get("/trips").status_code == 401


def test_login_form_fallback_redirects() -> None:
    with TestClient(_app()) as client:
        bad = client.post(
            "/auth/login",
            data={"username": "alice", "password": "wrong", "next": "/"},
            follow_redirects=False,
        )
        assert bad.status_code == 303
        assert bad.headers["location"] == "/login?error=invalid"

        good = client.post(
            "/auth/login",
            data={"username": "alice", "password": PASSWORD, "next": "/"},
            follow_redirects=False,
        )
        assert good.status_code == 303
        assert good.headers["location"] == "/"


def test_login_is_rate_limited_after_repeated_failures() -> None:
    with TestClient(
        _app(login_max_failures=2, login_lock_seconds=60)
    ) as client:
        assert client.post(
            "/auth/login", json={"username": "alice", "password": "x"}
        ).status_code == 401
        assert client.post(
            "/auth/login", json={"username": "alice", "password": "x"}
        ).status_code == 401
        limited = client.post(
            "/auth/login", json={"username": "alice", "password": PASSWORD}
        )
        assert limited.status_code == 429
        assert int(limited.headers["retry-after"]) >= 1


def test_wrong_username_and_overlong_input_are_rejected() -> None:
    with TestClient(_app()) as client:
        wrong_user = client.post(
            "/auth/login",
            json={"username": "mallory", "password": PASSWORD},
        )
        assert wrong_user.status_code == 401

        too_long = client.post(
            "/auth/login",
            json={"username": "a" * 65, "password": PASSWORD},
        )
        assert too_long.status_code == 401


def test_secure_cookie_and_hsts_when_https_enabled() -> None:
    with TestClient(_app(https_enabled=True)) as client:
        response = client.post(
            "/auth/login",
            json={"username": "alice", "password": PASSWORD},
        )
        assert response.status_code == 200
        assert "secure" in response.headers["set-cookie"]
        page = client.get("/login")
        assert "Strict-Transport-Security" in page.headers


def test_security_headers_on_login_page() -> None:
    with TestClient(_app()) as client:
        response = client.get("/login")
        assert response.status_code == 200
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert "default-src 'self'" in response.headers["content-security-policy"]
        assert response.headers["cache-control"] == "no-store"


def test_auth_enabled_without_credentials_fails_closed() -> None:
    with pytest.raises(RuntimeError, match="登录鉴权已启用"):
        create_app(
            settings=Settings(
                auth_enabled=True,
                auth_password_hash="",
                session_secret="",
            )
        )


def test_short_session_secret_is_rejected() -> None:
    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        create_app(settings=_settings(session_secret="too-short"))


def test_malformed_password_hash_is_rejected() -> None:
    with pytest.raises(RuntimeError, match="AUTH_PASSWORD_HASH"):
        create_app(settings=_settings(auth_password_hash="not-a-real-hash"))
