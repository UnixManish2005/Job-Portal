"""Configuration loading.

Secrets are read, in order of priority, from:
1. Streamlit secrets (.streamlit/secrets.toml locally, or the Secrets panel on
   Streamlit Community Cloud)
2. Environment variables (optionally loaded from a local .env file)

Never hard-code credentials. Only the Supabase *anon* (publishable) key is
used by the app; the service-role key must never be configured here.
"""

from __future__ import annotations

import os
from pathlib import Path
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

try:  # python-dotenv is optional at runtime
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

DEFAULT_OPENAI_MODEL = "gpt-6.1-terra"
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LOGO = "assets/organisation_logo.png"


class ConfigurationError(RuntimeError):
    """Raised when required configuration is missing or unsafe."""


def _from_streamlit_secrets(key: str) -> Any:
    try:
        import streamlit as st

        if key in st.secrets:
            return st.secrets[key]
    except Exception:  # secrets file missing or Streamlit not running
        return None
    return None


def get_config_value(key: str, default: Any = None) -> Any:
    value = _from_streamlit_secrets(key)
    if value in (None, ""):
        value = os.environ.get(key, default)
    if isinstance(value, str):
        value = value.strip()
    return value if value not in ("",) else default


def _looks_like_service_role_key(key: str) -> bool:
    """Detect a Supabase service-role key so it is never used in the client."""
    if key.startswith("sb_secret_"):
        return True
    parts = key.split(".")
    if len(parts) == 3:  # legacy JWT-style key; inspect the role claim
        import base64
        import json

        try:
            padded = parts[1] + "=" * (-len(parts[1]) % 4)
            claims = json.loads(base64.urlsafe_b64decode(padded))
            return claims.get("role") == "service_role"
        except Exception:
            return False
    return False


@dataclass(frozen=True)
class Settings:
    supabase_url: str
    supabase_anon_key: str
    openai_api_key: str | None
    openai_model: str
    organisation_name: str
    max_upload_mb: int
    ai_timeout_seconds: int
    logo_path: str | None = None

    @property
    def ai_enabled(self) -> bool:
        return bool(self.openai_api_key)

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


def missing_required_settings() -> list[str]:
    return [k for k in ("SUPABASE_URL", "SUPABASE_ANON_KEY") if not get_config_value(k)]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    missing = missing_required_settings()
    if missing:
        raise ConfigurationError("Missing required settings: " + ", ".join(missing))
    anon_key = str(get_config_value("SUPABASE_ANON_KEY"))
    if _looks_like_service_role_key(anon_key):
        raise ConfigurationError(
            "SUPABASE_ANON_KEY contains a service-role/secret key. Use the anon (publishable) key; "
            "the service-role key must never be used in the Streamlit app."
        )
    url = str(get_config_value("SUPABASE_URL")).rstrip("/")
    if not url.startswith("https://") and "localhost" not in url and "127.0.0.1" not in url:
        raise ConfigurationError("SUPABASE_URL must start with https://")
    try:
        max_mb = int(get_config_value("MAX_UPLOAD_MB", 5))
    except (TypeError, ValueError):
        max_mb = 5
    try:
        ai_timeout = int(get_config_value("AI_TIMEOUT_SECONDS", 60))
    except (TypeError, ValueError):
        ai_timeout = 60
    return Settings(
        supabase_url=url,
        supabase_anon_key=anon_key,
        openai_api_key=get_config_value("OPENAI_API_KEY") or None,
        openai_model=str(get_config_value("OPENAI_MODEL", DEFAULT_OPENAI_MODEL)),
        organisation_name=str(get_config_value("ORGANISATION_NAME", "Training Organisation")),
        max_upload_mb=max(1, min(max_mb, 5)),  # bucket limit is 5 MB
        ai_timeout_seconds=max(10, min(ai_timeout, 180)),
        logo_path=resolve_logo_path(get_config_value("ORGANISATION_LOGO", DEFAULT_LOGO)),
    )


def resolve_logo_path(value: str | None) -> str | None:
    """Return an existing PNG/JPG logo path (relative paths are from the project root), else None."""
    if not value:
        return None
    path = Path(str(value))
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg"}:
        return str(path)
    return None
