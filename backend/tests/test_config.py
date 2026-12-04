import pytest

from app.config import Settings


def test_settings_read_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_NAME", "TestIQ")
    monkeypatch.setenv("API_PORT", "9001")
    monkeypatch.setenv("LLM_API_KEY", "secret-value")

    settings = Settings()

    assert settings.app_name == "TestIQ"
    assert settings.api_port == 9001
    assert settings.llm_api_key is not None
    assert settings.llm_api_key.get_secret_value() == "secret-value"
    assert "secret-value" not in repr(settings)
