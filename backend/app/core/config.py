"""Application settings loaded from environment / .env file."""
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # --- Application ---
    APP_NAME: str = "FIDLEADS"
    ENV: str = "development"
    API_V1_PREFIX: str = "/api/v1"
    SECRET_KEY: str = "dev-secret-change-me-0123456789abcdef"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 14
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    # Comma list of platform-admin emails (+ users.is_admin flag).
    ADMIN_EMAILS: str = "vinutnaik60@gmail.com"

    # --- Database ---
    DATABASE_URL: str = "postgresql+psycopg2://fidleads:fidleads@localhost:5432/fidleads"

    # --- Redis (optional) ---
    REDIS_URL: str = "redis://localhost:6379/0"

    # --- Storage ---
    STORAGE_DIR: str = "./storage"
    # 95 MB keeps a multipart upload safely under the Cloudflare Worker's
    # 100 MB request-body limit (boundary + field headers overhead).
    MAX_UPLOAD_MB: int = 95

    # --- Static frontend (optional) ---
    # Directory with the built React app (e.g. /app/frontend/dist). When it
    # exists, the API serves the SPA too — one origin in production, no CORS.
    # Empty = API only (development: Vite serves the UI on :5173).
    FRONTEND_DIST: str = ""

    # --- Object storage for job outputs ---
    # "local": files under STORAGE_DIR only (development + tests).
    # "b2":    every output is mirrored to a Backblaze B2 bucket and restored
    #          from it on demand, so downloads survive hosts with an
    #          ephemeral filesystem (free-tier containers wipe local files
    #          on every redeploy / spin-down).
    STORAGE_BACKEND: str = "local"
    B2_KEY_ID: str = ""
    B2_APPLICATION_KEY: str = ""
    B2_BUCKET_NAME: str = ""

    # --- LinkedIn guest API proxy (Cloudflare Worker) ---
    # Render's shared free-tier egress IP is rate-limited by LinkedIn after
    # one request; the Worker's egress is not. Both empty = call LinkedIn
    # directly (local development/tests).
    LINKEDIN_PROXY_URL: str = ""
    LINKEDIN_PROXY_SECRET: str = ""

    # --- Billing ---
    RAZORPAY_KEY_ID: str | None = None
    RAZORPAY_KEY_SECRET: str | None = None
    RAZORPAY_WEBHOOK_SECRET: str | None = None
    GST_PERCENT: float = 18.0

    # --- Test mode ---
    # When true, every workspace gets an effectively unlimited credit pool
    # (topped up automatically) so all features can be exercised without
    # hitting plan limits. NEVER enable in production.
    UNLIMITED_CREDITS: bool = False
    UNLIMITED_CREDITS_FLOOR: int = 1_000_000

    # --- Web fetching (SSRF guard) ---
    # When true, the crawler may fetch private/loopback addresses (used by
    # the test suite's local fixture server). NEVER enable in production.
    ALLOW_PRIVATE_FETCH: bool = False
    # Optional outbound proxy for search/crawl lookups (e.g. rotating
    # residential proxy). Empty = direct connection.
    PROXY_URL: str = ""

    # --- Credits per plan (monthly) ---
    FREE_MONTHLY_CREDITS: int = 100
    STARTER_MONTHLY_CREDITS: int = 5000
    PRO_MONTHLY_CREDITS: int = 30000
    BUSINESS_MONTHLY_CREDITS: int = 80000

    # --- Limits ---
    RATE_LIMIT_AUTH_PER_MINUTE: int = 20
    RATE_LIMIT_TOOLS_PER_MINUTE: int = 60
    BATCH_SIZE: int = 500

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def payments_configured(self) -> bool:
        return bool(self.RAZORPAY_KEY_ID and self.RAZORPAY_KEY_SECRET)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
