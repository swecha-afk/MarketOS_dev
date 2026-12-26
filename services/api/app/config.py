from functools import lru_cache
from typing import Optional

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "MarketOS"
    environment: str = Field(
        default="development",
        validation_alias=AliasChoices("MARKETOS_ENV", "ENVIRONMENT"),
    )
    api_v1_prefix: str = "/api/v1"
    database_url: str = "postgresql+psycopg://marketos:marketos@localhost:5432/marketos"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret: str = Field(
        default="change-this-in-production",
        validation_alias=AliasChoices("MARKETOS_JWT_SECRET", "JWT_SECRET"),
    )
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    cors_origins: str = Field(
        default="http://localhost:5173",
        validation_alias=AliasChoices("MARKETOS_CORS_ORIGINS", "CORS_ORIGINS"),
    )
    llm_provider: str = Field(default="auto", validation_alias="LLM_PROVIDER")
    gemini_api_key: Optional[SecretStr] = Field(default=None, validation_alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-flash", validation_alias="GEMINI_MODEL")
    llm_timeout_seconds: float = Field(default=20.0, gt=0, le=120, validation_alias="LLM_TIMEOUT_SECONDS")
    llm_max_retries: int = Field(default=2, ge=0, le=5, validation_alias="LLM_MAX_RETRIES")

    demo_mode: bool = Field(default=False, validation_alias="MARKETOS_DEMO_MODE")
    web_dist_dir: Optional[str] = Field(default=None, validation_alias="MARKETOS_WEB_DIST")
    rate_limit_enabled: bool = Field(default=True, validation_alias="MARKETOS_RATE_LIMIT")

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @field_validator("gemini_api_key", mode="before")
    @classmethod
    def blank_secret_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("database_url")
    @classmethod
    def use_psycopg_driver(cls, value: str) -> str:
        """Hosts such as Render and Heroku hand out driverless postgres:// URLs."""
        for prefix in ("postgres://", "postgresql://"):
            if value.startswith(prefix):
                return "postgresql+psycopg://" + value.removeprefix(prefix)
        return value

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @model_validator(mode="after")
    def require_production_jwt_secret(self) -> "Settings":
        if self.environment == "production" and (
            self.jwt_secret == "change-this-in-production" or len(self.jwt_secret) < 32
        ):
            raise ValueError("Set MARKETOS_JWT_SECRET to a random value of at least 32 characters in production")
        if self.llm_provider not in ("auto", "gemini", "rules"):
            raise ValueError("LLM_PROVIDER must be 'auto', 'gemini' or 'rules'")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
