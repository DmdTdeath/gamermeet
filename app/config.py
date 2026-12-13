"""Settings, read from environment variables (and a local .env file)."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class DbSettings(BaseSettings):
    """Only what Alembic needs, so migrations run without a bot token."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://gamermeet:change-me@localhost:5432/gamermeet"


class Settings(DbSettings):
    # SecretStr: printing or logging the settings (or a traceback) shows ********, never the token.
    bot_token: SecretStr = Field(min_length=20)
    admin_ids: str = ""
    redis_url: str = "redis://localhost:6379/0"

    bot_username: str = Field(default="gamermeetbot", pattern=r"^[A-Za-z0-9_]{5,32}$")  # for invite links
    # Channel new users are invited to follow before registering. Skippable; empty turns the step off.
    channel_url: str = Field(default="https://t.me/gamersmeet", pattern=r"^(https://t\.me/[A-Za-z0-9_+\-]+)?$")
    default_language: str = "en"
    log_level: str = "INFO"

    # Daily limits. Skips are always unlimited.
    free_likes_per_day: int = Field(default=10, ge=0)
    free_super_likes_per_day: int = Field(default=1, ge=0)
    premium_super_likes_per_day: int = Field(default=5, ge=0)

    # Premium price for one month, in Telegram Stars. Longer plans are discounted
    # from this in app/services/premium.py. 385 Stars is about 5 USD at Telegram's
    # published rate of roughly 0.013 USD per Star; adjust it if that rate changes.
    premium_month_stars: int = Field(default=385, ge=1)

    # Anti-spam.
    likes_per_hour: int = Field(default=60, ge=1)  # applies to premium (unlimited daily likes)
    actions_per_10s: int = Field(default=15, ge=1)

    @field_validator("admin_ids")
    @classmethod
    def _admin_ids_are_numbers(cls, value: str) -> str:
        for part in value.split(","):
            part = part.strip()
            if part and not (part.isdecimal() and int(part) > 0):
                raise ValueError("ADMIN_IDS must be comma-separated numeric Telegram IDs, e.g. 123456789,987654321")
        return value

    @property
    def admin_id_set(self) -> frozenset[int]:
        ids: set[int] = set()
        for part in self.admin_ids.split(","):
            part = part.strip()
            if part:
                ids.add(int(part))
        return frozenset(ids)


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
