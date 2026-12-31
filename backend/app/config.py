from functools import lru_cache

from pydantic import field_validator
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

    DATABASE_URL: str | None = None
    DATABASE_PATH: str = "/data/finance.db"
    DATABASE_POOL_SIZE: int = 5
    DATABASE_MAX_OVERFLOW: int = 10
    DATABASE_POOL_RECYCLE_SECONDS: int = 1800
    SQLITE_JOURNAL_MODE: str | None = None
    SQLITE_BUSY_TIMEOUT_MS: int = 30000

    SECRET_KEY: str = "change-me-in-production-use-a-long-random-secret-key"
    ALLOW_INSECURE_SECRET_KEY: bool = False
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7  # 7 days
    COOKIE_NAME: str = "finance_session"

    ALLOW_REGISTRATION: bool = True
    FORWARDED_ALLOW_IPS: str = "127.0.0.1,::1"
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    STATIC_DIR: str | None = None

    LOGIN_RATE_LIMIT_ATTEMPTS: int = 10
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 60
    LOGIN_RATE_LIMIT_MAX_KEYS: int = 10000
    REGISTER_RATE_LIMIT_ATTEMPTS: int = 5
    REGISTER_RATE_LIMIT_WINDOW_SECONDS: int = 300
    PASSWORD_CHANGE_RATE_LIMIT_ATTEMPTS: int = 5
    PASSWORD_CHANGE_RATE_LIMIT_WINDOW_SECONDS: int = 300
    ASSISTANT_ASK_RATE_LIMIT_ATTEMPTS: int = 20
    ASSISTANT_ASK_RATE_LIMIT_WINDOW_SECONDS: int = 60

    SMTP_ENCRYPTION_KEY: str | None = None
    SMTP_ENCRYPTION_FALLBACK_KEYS: str = ""

    EMAIL_SCHEDULER_ENABLED: bool = True
    EMAIL_SCHEDULER_INTERVAL_MINUTES: int = 60
    SMTP_TIMEOUT_SECONDS: int = 15
    SMTP_ALLOW_PRIVATE_HOSTS: bool = False
    SMTP_ALLOWED_PORTS: str = "25,465,587,2525"
    ASSISTANT_ALLOW_PRIVATE_HOSTS: bool = False

    @field_validator("DATABASE_URL", "SMTP_ENCRYPTION_KEY", mode="before")
    @classmethod
    def _normalize_empty_optional_string(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if isinstance(value, str):
            cleaned = value.strip()
            return cleaned if cleaned else None
        return value

    @property
    def trusted_proxy_cidrs(self) -> list[str]:
        return [
            entry.strip()
            for entry in self.FORWARDED_ALLOW_IPS.split(",")
            if entry.strip()
        ]

    @property
    def smtp_allowed_ports_set(self) -> frozenset[int]:
        ports: set[int] = set()
        for raw in self.SMTP_ALLOWED_PORTS.split(","):
            raw = raw.strip()
            if raw.isdigit():
                port = int(raw)
                if 1 <= port <= 65535:
                    ports.add(port)
        return frozenset(ports)

    @property
    def cors_origins_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.CORS_ORIGINS.split(",")
            if origin.strip()
        ]

    @property
    def smtp_encryption_keys(self) -> list[str]:
        """Return ordered SMTP encryption key material (primary first, then fallbacks).

        Prefers dedicated SMTP_ENCRYPTION_KEY when set (key separation from SECRET_KEY),
        followed by any comma-separated SMTP_ENCRYPTION_FALLBACK_KEYS and SECRET_KEY
        so previously encrypted credentials stay decryptable across rotations.
        """
        keys: list[str] = []
        if self.SMTP_ENCRYPTION_KEY:
            keys.append(self.SMTP_ENCRYPTION_KEY)
        for raw in self.SMTP_ENCRYPTION_FALLBACK_KEYS.split(","):
            cleaned = raw.strip()
            if cleaned and cleaned not in keys:
                keys.append(cleaned)
        secret = (self.SECRET_KEY or "").strip()
        if secret and secret not in keys:
            keys.append(secret)
        return keys


@lru_cache
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()


settings = get_settings()

INSECURE_DEFAULT_SECRET_KEYS = frozenset({
    "",
    "change-me-in-production-use-a-long-random-secret-key",
    "change-me",
    "secret",
})
MIN_SECRET_KEY_LENGTH = 32


def validate_secret_key(app_settings: Settings) -> None:
    """Refuse to start with a placeholder, empty, or short SECRET_KEY unless explicitly bypassed."""
    if app_settings.ALLOW_INSECURE_SECRET_KEY:
        return
    key = (app_settings.SECRET_KEY or "").strip()
    if key in INSECURE_DEFAULT_SECRET_KEYS or len(key) < MIN_SECRET_KEY_LENGTH:
        raise RuntimeError(
            "SECRET_KEY must be set to a unique random value of at least "
            f"{MIN_SECRET_KEY_LENGTH} characters. Generate one with: "
            "python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )
