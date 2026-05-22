from typing import Literal, Optional

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables.

    Phase A vars are required. Phase B+ vars are optional so the app
    boots in skeleton mode without them.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ===== Phase A — Required =====
    APP_ENV: Literal["development", "production"] = Field(default="development")
    LOG_LEVEL: str = Field(default="info")
    PORT: int = Field(default=8000)

    # ===== Phase B — Supabase =====
    SUPABASE_URL: Optional[str] = Field(default=None)
    SUPABASE_SERVICE_ROLE_KEY: Optional[str] = Field(default=None)
    SUPABASE_JWT_SECRET: Optional[str] = Field(default=None)

    # ===== Phase B — Meta OAuth + Webhooks =====
    META_APP_ID: Optional[str] = Field(default=None)
    META_APP_SECRET: Optional[str] = Field(default=None)
    META_GRAPH_API_VERSION: str = Field(default="v23.0")
    META_OAUTH_REDIRECT_URI: Optional[str] = Field(default=None)
    META_OAUTH_SCOPES: Optional[str] = Field(default=None)
    META_WEBHOOK_VERIFY_TOKEN: Optional[str] = Field(default=None)
    OAUTH_STATE_SIGNING_SECRET: Optional[str] = Field(default=None)
    OAUTH_SUCCESS_REDIRECT_URL: Optional[str] = Field(default=None)
    OAUTH_FAILURE_REDIRECT_URL: Optional[str] = Field(default=None)

    # ===== Phase B — FastAPI → n8n handoff =====
    N8N_INTERNAL_TRIGGER_URL: Optional[str] = Field(default=None)
    N8N_INTERNAL_AUTH_SECRET: Optional[str] = Field(default=None)


settings = Settings()
