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


@dataclass(frozen=True)
class AIProvider:
    """An AI service reachable through the OpenAI Python SDK."""

    key: str
    label: str
    base_url: str | None      # None = OpenAI itself
    default_model: str
    api_style: str            # "responses" (OpenAI) or "chat" (OpenAI-compatible chat completions)
    max_input_chars: int      # resume text sent per request (smaller for low per-minute token limits)
    key_env: str              # provider-specific key name also accepted
    free_tier_note: str = ""


AI_PROVIDERS: dict[str, AIProvider] = {
    "gemini": AIProvider(
        "gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/",
        "gemini-3.5-flash", "chat", 15000, "GEMINI_API_KEY",
        "Google's free tier may use submitted content to improve Google products. Names, emails and phone "
        "numbers are removed before sending, but tell students that AI assistance is used.",
    ),
    "groq": AIProvider(
        "groq", "Groq", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b", "chat", 8000, "GROQ_API_KEY",
        "Groq's free plan has low per-minute limits; if you see 'busy or over quota', wait a minute and retry.",
    ),
    "openai": AIProvider("openai", "OpenAI", None, "gpt-6.1-terra", "responses", 15000, "OPENAI_API_KEY"),
}
DEFAULT_OPENAI_MODEL = AI_PROVIDERS["openai"].default_model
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
    ai_api_key: str | None
    ai_model: str
    organisation_name: str
    max_upload_mb: int
    ai_timeout_seconds: int
    logo_path: str | None = None
    ai_provider: AIProvider | None = None

    @property
    def ai_enabled(self) -> bool:
        return bool(self.ai_api_key and self.ai_provider)

    @property
    def ai_label(self) -> str:
        return f"{self.ai_provider.label} · {self.ai_model}" if self.ai_enabled else "off"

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
    provider, ai_key, ai_model = resolve_ai_settings()
    return Settings(
        supabase_url=url,
        supabase_anon_key=anon_key,
        ai_provider=provider,
        ai_api_key=ai_key,
        ai_model=ai_model,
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


def resolve_ai_settings() -> tuple[AIProvider | None, str | None, str]:
    """Work out the AI provider, key and model.

    * AI_PROVIDER = gemini | groq | openai | none chooses the service explicitly.
    * Without AI_PROVIDER, the first key found decides: GEMINI_API_KEY, GROQ_API_KEY,
      then OPENAI_API_KEY (older configurations keep working unchanged).
    * The key is AI_API_KEY, or the provider's own key name. AI_MODEL overrides the
      provider's default model (OPENAI_MODEL is still honoured for OpenAI).
    """
    choice = str(get_config_value("AI_PROVIDER", "") or "").strip().lower()
    if choice in {"none", "off", "disabled"}:
        return None, None, ""
    if choice and choice not in AI_PROVIDERS:
        raise ConfigurationError(
            f"AI_PROVIDER '{choice}' is not supported. Use one of: {', '.join(AI_PROVIDERS)} or none.")
    if not choice:
        choice = next((k for k in ("gemini", "groq", "openai") if get_config_value(AI_PROVIDERS[k].key_env)), "")
        if not choice and get_config_value("AI_API_KEY"):
            choice = "gemini"
    if not choice:
        return None, None, ""
    provider = AI_PROVIDERS[choice]
    key = get_config_value("AI_API_KEY") or get_config_value(provider.key_env) or None
    model = get_config_value("AI_MODEL") or (get_config_value("OPENAI_MODEL") if choice == "openai" else None)
    return provider, key, str(model or provider.default_model)
