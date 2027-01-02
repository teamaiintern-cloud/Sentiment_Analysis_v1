"""Load runtime settings deterministically from .env. Never log secret values."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = Path(__file__).resolve().parents[3]


def resolve_env_file() -> Path:
    """Resolve `.env` deterministically via __file__, independent of CWD."""
    candidates = [PROJECT_ROOT / ".env", BACKEND_ROOT / ".env"]
    for path in candidates:
        if path.is_file():
            return path
    return PROJECT_ROOT / ".env"


ENV_FILE_PATH = resolve_env_file()
if ENV_FILE_PATH.is_file():
    # override=True prevents stale OS environment variables from corrupting .env keys
    load_dotenv(ENV_FILE_PATH, override=True)


def sanitize_secret(raw: str | None) -> str:
    if not raw:
        return ""
    return str(raw).strip().strip('"').strip("'").strip()


def mask_secret(raw: str | None) -> str | None:
    clean = sanitize_secret(raw)
    if not clean:
        return None
    if len(clean) <= 10:
        return f"{clean[:3]}...({len(clean)} chars)"
    return f"{clean[:6]}...{clean[-4:]}"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(ENV_FILE_PATH), extra="ignore")

    database_url: str = Field(alias="DATABASE_URL")
    supabase_url: str = Field(alias="NEXT_PUBLIC_SUPABASE_URL")
    supabase_publishable_key: str = Field(alias="NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY")
    supabase_secret_key: str | None = Field(default=None, alias="SUPABASE_SECRET_KEY")
    pii_vault_key: str | None = Field(default=None, alias="PII_VAULT_KEY")
    pii_vault_ttl_days: int = Field(default=30, alias="PII_VAULT_TTL_DAYS")
    gemini_api_key: str | None = Field(default=None, alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-flash", alias="GEMINI_MODEL")
    translation_provider: str = Field(default="gemini", alias="TRANSLATION_PROVIDER")
    transcription_provider: str = Field(default="groq", alias="TRANSCRIPTION_PROVIDER")
    llm_provider: str = Field(default="gemini", alias="LLM_PROVIDER")
    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")
    groq_api_key: str | None = Field(default=None, alias="GROQ_API_KEY")
    whisper_model: str = Field(default="whisper-large-v3", alias="WHISPER_MODEL")
    insights_track_b: bool = Field(default=False, alias="INSIGHTS_TRACK_B")
    insights_cluster_algorithm: str = Field(default="agglomerative", alias="INSIGHTS_CLUSTER_ALGORITHM")
    uploads_dir: str = Field(
        default=str(BACKEND_ROOT / "storage" / "uploads"),
        alias="UPLOADS_DIR",
    )

    @field_validator("gemini_api_key", "openai_api_key", "groq_api_key", "pii_vault_key", mode="before")
    @classmethod
    def _clean_secret(cls, value: str | None) -> str | None:
        cleaned = sanitize_secret(value)
        return cleaned or None

    @field_validator("gemini_model", mode="before")
    @classmethod
    def _clean_model(cls, value: str | None) -> str:
        cleaned = sanitize_secret(value)
        return cleaned or "gemini-2.5-flash"

    def uploads_path(self) -> Path:
        path = Path(self.uploads_dir)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def gemini_key_diagnostics(self) -> dict:
        env_key = sanitize_secret(os.environ.get("GEMINI_API_KEY"))
        settings_key = sanitize_secret(self.gemini_api_key)
        google_key = sanitize_secret(os.environ.get("GOOGLE_API_KEY"))
        active_key = env_key or settings_key
        source = "GEMINI_API_KEY (os.environ/.env)" if env_key else ("Settings.gemini_api_key (.env)" if settings_key else "unset")
        return {
            "env_file": str(ENV_FILE_PATH),
            "env_file_exists": ENV_FILE_PATH.is_file(),
            "key_loaded": bool(active_key),
            "key_prefix_masked": mask_secret(active_key),
            "key_length": len(active_key),
            "key_source": source,
            "google_api_key_conflict": bool(google_key and google_key != active_key),
            "model": self.gemini_model or "gemini-2.5-flash",
        }

    def sqlalchemy_url(self) -> str:
        parsed = urlparse(self.database_url)
        host = parsed.hostname or ""
        if parsed.port != 5432 or "pooler.supabase.com" not in host:
            raise RuntimeError("DATABASE_URL must use the IPv4 session pooler on port 5432")
        if host.startswith("db.") and host.endswith(".supabase.co"):
            raise RuntimeError("Direct IPv6 database connections are not allowed")
        url = self.database_url
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://") :]
        elif url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://") :]
        if "sslmode=" not in url:
            url += ("&" if "?" in url else "?") + "sslmode=require"
        return url


@lru_cache
def get_settings() -> Settings:
    """Cached settings loaded from `.env`."""
    return Settings()

