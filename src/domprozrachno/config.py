from typing import Literal

from pydantic import Field, HttpUrl, IPvAnyAddress, PostgresDsn, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["development", "test", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="forbid",
        hide_input_in_errors=True,
    )

    database_url: PostgresDsn = Field(repr=False)
    jwt_secret: SecretStr | None = Field(default=None, min_length=32)
    provider_secret: SecretStr | None = Field(default=None, min_length=32)
    scheduler_secret: SecretStr | None = Field(default=None, min_length=32)
    broker_url: str | None = Field(default=None, repr=False)
    cache_url: str | None = Field(default=None, repr=False)
    otlp_endpoint: str | None = Field(default=None, repr=False)
    trace_sample_rate: float = Field(1.0, ge=0, le=1)
    report_cache_ttl: int = Field(30, ge=1, le=300)
    event_retry_limit: int = Field(5, ge=1, le=8)
    sandbox_checkout_url: HttpUrl | None = None
    cors_origins: list[str] = Field(default_factory=list)
    app_env: Environment = "development"
    app_version: str = Field("0.10.0", min_length=1, max_length=64, pattern=r"^\S+$")
    host: IPvAnyAddress = Field(default="127.0.0.1", validate_default=True)
    port: int = Field(8080, ge=1, le=65535)
    log_level: Literal["debug", "info", "warning", "error"] = "info"

    def required_secret(
        self, name: Literal["jwt_secret", "provider_secret", "scheduler_secret"]
    ) -> str:
        value: SecretStr | None = getattr(self, name)
        if value is None:
            raise ValueError(f"Задайте {name.upper()} перед запуском сервиса.")
        return value.get_secret_value()


def get_settings() -> Settings:
    return Settings.model_validate({})
