from __future__ import annotations

import os

import pytest

from travel_agent.config import get_settings


os.environ.setdefault("AUTH_ENABLED", "false")
os.environ.setdefault("HTTPS_ENABLED", "false")


@pytest.fixture(autouse=True)
def _isolate_settings() -> None:
    os.environ["AUTH_ENABLED"] = "false"
    os.environ["HTTPS_ENABLED"] = "false"
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
