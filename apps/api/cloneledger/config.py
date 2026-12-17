"""Settings, read from the environment (prefix CLONELEDGER_) or a local .env file."""

from functools import lru_cache
from typing import Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "development-only-secret-do-not-deploy"  # noqa: S105


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CLONELEDGER_", env_file=".env", extra="ignore")

    environment: str = "development"
    database_url: str = (
        "postgresql+psycopg://cloneledger_app:cloneledger_app@localhost:5432/cloneledger"
    )
    """Connection for the service. Must be a role that is subject to row-level security."""
    admin_database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/cloneledger"
    """Connection for migrations and for jobs that have to list every organization."""
    jwt_secret: SecretStr = SecretStr(DEV_JWT_SECRET)
    access_token_minutes: int = 12 * 60
    trace_base_url: str = "https://trace.example.invalid"
    """Start of the address in every QR code. Set it before printing labels for real use."""

    @model_validator(mode="after")
    def _require_real_secret(self) -> Self:
        secret = self.jwt_secret.get_secret_value()
        if self.environment not in ("development", "test") and (
            secret == DEV_JWT_SECRET or len(secret) < 32
        ):
            raise ValueError("set CLONELEDGER_JWT_SECRET to at least 32 random characters")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
