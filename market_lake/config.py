from __future__ import annotations

from functools import lru_cache
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(..., alias="DATABASE_URL")
    default_league_slug: str = Field(
        default="conquerors-of-wraeclast",
        alias="DEFAULT_LEAGUE_SLUG",
    )
    http_timeout_sec: float = Field(default=20.0, alias="HTTP_TIMEOUT_SEC", ge=3.0, le=120.0)
    poe_ninja_user_agent: str = Field(
        default="poe2-market-lake/0.1 (personal analytics)",
        alias="POE_NINJA_USER_AGENT",
    )
    poe2_client_log: str | None = Field(default=None, alias="POE2_CLIENT_LOG")
    @field_validator("database_url")
    @classmethod
    def normalize_database_url(cls, raw_url: str) -> str:
        url = raw_url.strip()
        if not url:
            raise ValueError("DATABASE_URL не может быть пустым.")

        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url.removeprefix("postgres://")
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url.removeprefix("postgresql://")

        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        is_local = parts.hostname in {"localhost", "127.0.0.1"}
        if not is_local and "sslmode" not in query:
            query["sslmode"] = "require"

        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()