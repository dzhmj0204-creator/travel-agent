from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


CLOUD_LLM_PROVIDERS = {
    "openai",
    "openai_compatible",
    "deepseek",
    "moonshot",
    "dashscope",
    "qwen",
}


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
    llm_json_mode: bool = True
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

    auth_enabled: bool = True
    auth_username: str = "traveler"
    auth_password_hash: str = ""
    session_secret: str = ""
    session_cookie_name: str = "travel_session"
    session_max_age_seconds: int = Field(default=604800, ge=300, le=2592000)
    session_cookie_secure: bool | None = None
    login_max_failures: int = Field(default=5, ge=1, le=50)
    login_window_seconds: float = Field(default=600.0, gt=0)
    login_lock_seconds: float = Field(default=300.0, gt=0)

    https_enabled: bool = False
    https_port: int = Field(default=8443, ge=1, le=65535)
    ssl_certfile: str = r"D:\Codex\travel-agent\certs\localhost.pem"
    ssl_keyfile: str = r"D:\Codex\travel-agent\certs\localhost-key.pem"

    @property
    def web_dir(self) -> Path:
        return Path(__file__).resolve().parents[2] / "web"

    @property
    def checkpoint_path(self) -> Path:
        return Path(self.checkpoint_db_path)

    @property
    def auth_configured(self) -> bool:
        return bool(
            self.auth_enabled
            and self.auth_password_hash.strip()
            and self.session_secret.strip()
        )

    @property
    def auth_status(self) -> str:
        if not self.auth_enabled:
            return "disabled"
        if not self.auth_password_hash.strip():
            return "error: AUTH_PASSWORD_HASH 未设置"
        if not self.session_secret.strip():
            return "error: SESSION_SECRET 未设置"
        return "ok"

    @property
    def cookie_secure(self) -> bool:
        if self.session_cookie_secure is None:
            return self.https_enabled
        return self.session_cookie_secure

    @property
    def llm_provider_name(self) -> str:
        return self.llm_provider.strip().lower()

    @property
    def llm_configured(self) -> bool:
        provider = self.llm_provider_name
        if provider == "ollama":
            return True
        if provider not in CLOUD_LLM_PROVIDERS:
            return False
        return bool(self.llm_api_key and self.llm_api_key.strip())

    @property
    def llm_label(self) -> str:
        return f"{self.llm_provider_name}:{self.llm_model}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
