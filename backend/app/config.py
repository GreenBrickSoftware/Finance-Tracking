from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "Debt & Cashflow Tracker"
    APP_VERSION: str = "0.1.0"

    DATABASE_PATH: str = "/data/finance.db"
    SQLITE_JOURNAL_MODE: str | None = None
    SQLITE_BUSY_TIMEOUT_MS: int = 30000

    SECRET_KEY: str = "change-me-in-production-use-a-long-random-secret-key"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7  # 7 days
    COOKIE_NAME: str = "finance_session"

    ALLOW_REGISTRATION: bool = True
    FORWARDED_ALLOW_IPS: str = "*"
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    STATIC_DIR: str | None = None

    LOGIN_RATE_LIMIT_ATTEMPTS: int = 10
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 60

    EMAIL_SCHEDULER_ENABLED: bool = True
    EMAIL_SCHEDULER_INTERVAL_MINUTES: int = 60
    SMTP_TIMEOUT_SECONDS: int = 15

    @property
    def cors_origins_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.CORS_ORIGINS.split(",")
            if origin.strip()
        ]


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


settings = get_settings()
