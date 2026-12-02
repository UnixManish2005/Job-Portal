"""Supabase client management and safe query execution.

Security notes
* One Supabase client is created PER BROWSER SESSION and kept in
  ``st.session_state``. It is never cached globally (``st.cache_resource``),
  because the client carries the signed-in trainer's access token and a shared
  client would leak one trainer's session to another.
* Only the anon (publishable) key is used. Every query therefore runs as the
  signed-in user and is filtered by Row Level Security in the database.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, TypeVar

import streamlit as st

from config.settings import get_settings

logger = logging.getLogger(__name__)

CLIENT_KEY = "_supabase_client"
T = TypeVar("T")

# PostgreSQL / PostgREST error codes mapped to plain-English messages.
_FRIENDLY_ERRORS = {
    "42501": "You do not have permission to do this. Make sure your trainer account is active.",
    "23505": "A record with these details already exists (for example, the same email address).",
    "23503": "A related record could not be found. Refresh the page and try again.",
    "23514": "Some values are not allowed. Check the form and try again.",
    "22023": "Some values are not valid.",
    "22P02": "A value has the wrong format.",
    "PGRST301": "Your session has expired. Please sign in again.",
    "PGRST303": "Your session has expired. Please sign in again.",
}


class DatabaseError(RuntimeError):
    """A database operation failed. ``user_message`` is safe to show in the UI."""

    def __init__(self, user_message: str, *, code: str | None = None, detail: str | None = None):
        super().__init__(user_message)
        self.user_message = user_message
        self.code = code
        self.detail = detail


def create_supabase_client():
    """Create a new Supabase client using the anon key (no global caching)."""
    from supabase import ClientOptions, create_client

    settings = get_settings()
    options = ClientOptions(auto_refresh_token=False, persist_session=False)
    return create_client(settings.supabase_url, settings.supabase_anon_key, options=options)


def get_client():
    """Return this browser session's Supabase client, creating it if needed."""
    client = st.session_state.get(CLIENT_KEY)
    if client is None:
        client = create_supabase_client()
        st.session_state[CLIENT_KEY] = client
    return client


def reset_client() -> None:
    st.session_state.pop(CLIENT_KEY, None)


def _translate_error(exc: Exception, action: str) -> DatabaseError:
    code = getattr(exc, "code", None)
    message = getattr(exc, "message", None) or str(exc)
    if code in _FRIENDLY_ERRORS:
        friendly = _FRIENDLY_ERRORS[code]
        # Validation errors raised by create_assessment carry a useful message.
        if code in {"22023", "23503"} and message and len(message) < 200:
            friendly = f"{friendly} {message}"
        return DatabaseError(friendly, code=code, detail=message)
    lowered = message.lower()
    if "jwt" in lowered and "expired" in lowered:
        return DatabaseError(_FRIENDLY_ERRORS["PGRST301"], code="PGRST301", detail=message)
    if any(word in lowered for word in ("connect", "timed out", "timeout", "network", "name resolution")):
        return DatabaseError(
            "Could not reach the database. Check your internet connection and try again.",
            code=code, detail=message,
        )
    return DatabaseError(f"Could not {action}. Please try again.", code=code, detail=message)


def run(action: str, fn: Callable[[], T]) -> T:
    """Execute ``fn`` and convert any failure into a DatabaseError.

    ``action`` is a short phrase such as "load students" used in the message.
    """
    try:
        return fn()
    except DatabaseError:
        raise
    except Exception as exc:  # postgrest, storage, httpx and auth errors
        error = _translate_error(exc, action)
        logger.warning("Database error while trying to %s: %s (%s)", action, error.detail, error.code)
        raise error from exc


def execute(action: str, query: Any) -> list[dict[str, Any]]:
    """Run a PostgREST query builder and return its rows."""
    response = run(action, query.execute)
    data = getattr(response, "data", None)
    if data is None:
        return []
    if isinstance(data, list):
        return data
    return [data]
