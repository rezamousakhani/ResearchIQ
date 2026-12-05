"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic import NonNegativeInt, PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    """Typed settings. Field names map to upper-case env vars (APP_NAME, ...)."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "ResearchIQ"
    api_host: str = "127.0.0.1"
    api_port: int = 8000

    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: SecretStr | None = None
    llm_model: str = "gpt-4o-mini"

    # Public-demo usage protection (in-memory, single process).
    demo_enabled: bool = True  # kill switch: False -> protected routes return 503
    rate_limit_requests: PositiveInt = 5  # max requests per window, per identity
    rate_limit_window_seconds: PositiveInt = 60
    daily_visitor_quota: PositiveInt = 10  # max requests per UTC day, per identity
    daily_llm_limit: NonNegativeInt = 100  # max LLM calls per UTC day, all visitors
    cookie_secure: bool = False  # set True when served over HTTPS


@lru_cache
def get_settings() -> Settings:
    """Return the cached application settings."""
    return Settings()
