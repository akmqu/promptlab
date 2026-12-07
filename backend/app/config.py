from functools import lru_cache
from urllib.parse import urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "PromptLab API"
    app_base_url: str = "http://localhost:3000"
    database_url: str = "sqlite:///./promptlab.db"
    secret_key: str = "dev-only-change-me-promptlab-secret"
    session_cookie_name: str = "promptlab_session"
    session_cookie_secure: bool = False
    session_max_age_seconds: int = 60 * 60 * 24 * 14
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000,http://localhost:3001,http://127.0.0.1:3001"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    max_prompt_length: int = 12000
    ai_timeout_seconds: float = 45.0

    email_verification_ttl_seconds: int = 60 * 60 * 24
    email_verification_resend_cooldown_seconds: int = 60
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_from_name: str = "PromptLab"
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    smtp_timeout_seconds: float = 10.0

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host.strip() and self.smtp_from_email.strip())

    @property
    def normalized_app_base_url(self) -> str:
        raw = (self.app_base_url or "").strip().rstrip("/")
        parsed = urlparse(raw)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return "http://localhost:3000"
        return raw


@lru_cache
def get_settings() -> Settings:
    return Settings()