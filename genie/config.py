import os
import re
from ipaddress import ip_network
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Provider = Literal["groq", "gemini", "deterministic"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="GENIE_",
        extra="ignore",
        hide_input_in_errors=True,
        populate_by_name=True,
    )
    provider: Provider | Literal["auto"] = "auto"
    fallback_provider: Provider = "gemini"
    groq_key: SecretStr = Field(default="", validation_alias="GROQ_API_KEY")
    gemini_key: SecretStr = Field(default="", validation_alias="GEMINI_API_KEY")
    groq_model: str = Field(
        "openai/gpt-oss-120b", validation_alias="GROQ_MODEL", pattern=r"^[\w./-]{1,96}$"
    )
    gemini_model: str = Field(
        "gemini-3.5-flash-lite",
        validation_alias="GEMINI_MODEL",
        pattern=r"^[\w.-]{1,96}$",
    )
    temperature: float = Field(0, ge=0, le=2)
    max_output_tokens: int = Field(768, ge=128, le=4096)
    timeout_seconds: float = Field(15, gt=0, le=60)
    max_model_calls: int = Field(3, ge=1, le=3)
    max_tool_calls: int = Field(8, ge=1, le=20)
    memory_ttl_minutes: int = Field(30, ge=1, le=1440)
    enable_provider_fallback: bool = True
    enable_deterministic_fallback: bool = True
    debug: bool = False

    db: str = Field("twiggy.db", validation_alias="DB", min_length=1)
    port: int = Field(8000, validation_alias="PORT", ge=1, le=65535)
    public_host: str = Field("localhost", validation_alias="PUBLIC_HOST")
    trusted_proxies: str = Field("", validation_alias="TRUSTED_PROXIES")
    production: bool = False
    railway: bool = False
    diagnostics: bool = False
    busy_ms: int = Field(5000, ge=100, le=15000)
    guest_days: int = Field(7, ge=1, le=365)
    cleanup_batch: int = Field(100, ge=1, le=500)
    cleanup_minutes: int = Field(0, ge=0, le=1440)
    max_body_bytes: int = Field(65536, ge=1024, le=1048576)
    max_input_chars: int = Field(600, ge=16, le=600)
    cloud_enabled: bool = True
    groq_enabled: bool = True
    gemini_enabled: bool = True
    deadline_seconds: float = Field(14, gt=0, le=60)
    groq_seconds: float = Field(8, gt=0, le=60)
    gemini_seconds: float = Field(7, gt=0, le=60)
    groq_concurrency: int = Field(4, ge=1, le=64)
    gemini_concurrency: int = Field(3, ge=1, le=64)
    queue_size: int = Field(16, ge=0, le=512)
    queue_seconds: float = Field(0.6, ge=0, le=10)
    groq_cooldown: int = Field(60, ge=1, le=3600)
    gemini_cooldown: int = Field(60, ge=1, le=3600)
    max_backoff: int = Field(90, ge=1, le=3600)
    config_cooldown: int = Field(900, ge=1, le=86400)
    schema_cooldown: int = Field(120, ge=1, le=3600)
    token_rpm: int = Field(120, ge=1)
    signup_rpm: int = Field(20, ge=1)
    login_rpm: int = Field(30, ge=1)
    chat_rpm: int = Field(60, ge=1)
    invite_rpm: int = Field(20, ge=1)
    group_rpm: int = Field(60, ge=1)
    checkout_rpm: int = Field(30, ge=1)
    mcp_rpm: int = Field(600, ge=1)
    write_rpm: int = Field(120, ge=1)
    planning_rpm: int = Field(30, ge=1)
    global_rpm: int = Field(180, ge=1)
    groq_daily: int = Field(1500, ge=0)
    gemini_daily: int = Field(500, ge=0)
    user_daily: int = Field(80, ge=0)
    global_daily: int = Field(1800, ge=0)
    daily_usd: float | None = Field(None, gt=0, allow_inf_nan=False)
    reserve_usd: float = Field(0.025, gt=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def deployment(self):
        if self.railway or os.getenv("RAILWAY_SERVICE_ID"):
            self.railway = True
            if (
                not self.production
                or self.trusted_proxies
                or "," in self.public_host
                or self.public_host == "healthcheck.railway.app"
            ):
                raise ValueError(
                    "Railway requires production, one public host and no forwarded-header trust"
                )
        for host in self.public_host.split(","):
            if (
                not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host)
                or ".." in host
            ):
                raise ValueError("PUBLIC_HOST must contain exact lowercase hostnames")
        if self.trusted_proxies:
            for net in self.trusted_proxies.split(","):
                try:
                    if ip_network(net).prefixlen == 0:
                        raise ValueError
                except ValueError:
                    raise ValueError(
                        "Use explicit trusted proxy IPs or subnets"
                    ) from None
        if (
            not self.db.strip()
            or "\x00" in self.db
            or (
                self.db != ":memory:"
                and (Path(self.db).is_dir() or not Path(self.db).parent.is_dir())
            )
        ):
            raise ValueError("DB must name a file in an existing directory")
        if self.production and (
            self.debug or not Path(self.db).is_absolute() or self.db == ":memory:"
        ):
            raise ValueError(
                "Production requires an absolute persistent DB path and debug off"
            )
        return self

    def key(self, name):
        return getattr(self, name + "_key").get_secret_value().strip()

    def model(self, name):
        return getattr(self, name + "_model")


settings = Settings()
if settings.railway or settings.production and settings.db == "/state/twiggy.db":
    from .storage import writable

    writable()
