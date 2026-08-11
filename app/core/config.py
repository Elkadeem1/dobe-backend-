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
    SUPABASE_JWT_AUDIENCE: str = Field(default="authenticated")

    @property
    def supabase_jwks_url(self) -> Optional[str]:
        """JWKS endpoint derived from SUPABASE_URL (Decision #019)."""
        if not self.SUPABASE_URL:
            return None
        return f"{self.SUPABASE_URL.rstrip('/')}/auth/v1/.well-known/jwks.json"

    @property
    def supabase_jwt_issuer(self) -> Optional[str]:
        """JWT issuer derived from SUPABASE_URL (Decision #019)."""
        if not self.SUPABASE_URL:
            return None
        return f"{self.SUPABASE_URL.rstrip('/')}/auth/v1"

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

    # ===== Background jobs (Decision #031) =====
    JOBS_ENABLED: bool = Field(default=True)
    HEARTBEAT_INTERVAL_SECONDS: int = Field(default=60)

    # ===== Poller (Decisions #023, #032, #033) =====
    POLL_INTERVAL_SECONDS: int = Field(default=30)
    POSTS_PER_POLL: int = Field(default=25)
    POLL_WATERMARK_MARGIN_SECONDS: int = Field(default=60)


settings = Settings()
