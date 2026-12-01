from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    llm_provider: str = "ollama"
    llm_base_url: str = "http://127.0.0.1:11434"
    llm_model: str = "qwen3:8b"
    llm_api_key: str | None = None
    llm_timeout_seconds: float = Field(default=180.0, gt=0)
    llm_max_attempts: int = Field(default=2, ge=1, le=3)
    amap_api_key: str | None = None

    app_host: str = "127.0.0.1"
    app_port: int = Field(default=8000, ge=1, le=65535)
    database_url: str = ""
    checkpoint_db_path: str = r"D:\Codex\travel-agent\checkpoints.sqlite"
    max_concurrent_runs: int = Field(default=2, ge=1, le=8)
    event_buffer_size: int = Field(default=500, ge=50, le=5000)
    sse_heartbeat_seconds: float = Field(default=15.0, gt=0)
    run_retain_seconds: float = Field(default=600.0, gt=0)
    max_message_length: int = Field(default=2000, ge=1, le=10000)

    @property
    def web_dir(self) -> Path:
        return Path(__file__).resolve().parents[2] / "web"

    @property
    def checkpoint_path(self) -> Path:
        return Path(self.checkpoint_db_path)


@lru_cache
def get_settings() -> Settings:
    return Settings()
