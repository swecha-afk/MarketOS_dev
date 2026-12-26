import pytest
from pydantic import ValidationError

from app.config import get_settings


def test_production_requires_long_configured_jwt_secret(monkeypatch):
    monkeypatch.setenv("MARKETOS_ENV", "production")
    monkeypatch.setenv("MARKETOS_JWT_SECRET", "change-this-in-production")
    get_settings.cache_clear()
    with pytest.raises(ValidationError, match="at least 32 characters"):
        get_settings()

    monkeypatch.setenv("MARKETOS_JWT_SECRET", "a" * 48)
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.environment == "production"
    assert settings.jwt_secret == "a" * 48
    get_settings.cache_clear()
