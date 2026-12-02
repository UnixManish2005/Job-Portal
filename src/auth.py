"""Trainer authentication with Supabase Auth.

* Email + password sign-in only. There is no sign-up form in the app; trainer
  accounts are created by an administrator (see README) and public sign-ups
  should be disabled in the Supabase dashboard.
* A signed-in Supabase user must ALSO have an active row in ``public.trainers``.
  Anyone else is signed out immediately. RLS enforces the same rule in the
  database, so the check here is for user experience, not the only barrier.
* A simple per-session throttle slows down repeated failed sign-in attempts
  (Supabase also rate-limits authentication server-side).
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import streamlit as st

from src.database import DatabaseError, execute, get_client, reset_client
from src.validators import EMAIL_RE, clean_text

logger = logging.getLogger(__name__)

AUTH_KEY = "_trainer_auth"
ATTEMPTS_KEY = "_login_attempts"
MAX_ATTEMPTS = 5
LOCKOUT_SECONDS = 60


@dataclass(frozen=True)
class TrainerSession:
    user_id: str
    email: str
    trainer_id: str
    trainer_name: str


class AuthError(RuntimeError):
    """Sign-in failed; the message is safe to show to the user."""


def current_trainer() -> TrainerSession | None:
    return st.session_state.get(AUTH_KEY)


def is_authenticated() -> bool:
    return current_trainer() is not None


def _throttle_check() -> None:
    attempts = st.session_state.get(ATTEMPTS_KEY, {"count": 0, "since": time.time()})
    if attempts["count"] >= MAX_ATTEMPTS:
        wait = LOCKOUT_SECONDS - (time.time() - attempts["since"])
        if wait > 0:
            raise AuthError(f"Too many failed attempts. Please wait {int(wait) + 1} seconds and try again.")
        st.session_state[ATTEMPTS_KEY] = {"count": 0, "since": time.time()}


def _record_failure() -> None:
    attempts = st.session_state.get(ATTEMPTS_KEY, {"count": 0, "since": time.time()})
    if attempts["count"] == 0:
        attempts["since"] = time.time()
    attempts["count"] += 1
    st.session_state[ATTEMPTS_KEY] = attempts


def sign_in(email: str, password: str) -> TrainerSession:
    """Sign in a trainer. Raises AuthError with a user-friendly message."""
    _throttle_check()
    email = clean_text(email).lower()
    if not EMAIL_RE.match(email) or not password:
        raise AuthError("Enter your email address and password.")

    client = get_client()
    try:
        response = client.auth.sign_in_with_password({"email": email, "password": password})
    except Exception as exc:  # AuthApiError, network errors
        _record_failure()
        logger.info("Sign-in failed for %s: %s", email, exc)
        message = str(exc).lower()
        if "confirm" in message:
            raise AuthError("This account's email address has not been confirmed yet.") from exc
        if any(w in message for w in ("connect", "timeout", "network")):
            raise AuthError("Could not reach the authentication service. Check your connection.") from exc
        raise AuthError("Incorrect email or password.") from exc

    user = getattr(response, "user", None)
    if user is None or getattr(response, "session", None) is None:
        _record_failure()
        raise AuthError("Incorrect email or password.")

    try:
        rows = execute(
            "verify trainer access",
            client.table("trainers")
            .select("trainer_id, full_name, email, is_active")
            .eq("auth_user_id", user.id)
            .limit(1),
        )
    except DatabaseError as exc:
        sign_out()
        raise AuthError(exc.user_message) from exc

    if not rows or not rows[0].get("is_active"):
        sign_out()
        _record_failure()
        raise AuthError(
            "Your account is not authorised to use this portal. Ask an administrator to add you as a trainer."
        )

    trainer = TrainerSession(
        user_id=str(user.id),
        email=user.email or email,
        trainer_id=rows[0]["trainer_id"],
        trainer_name=rows[0]["full_name"],
    )
    st.session_state[AUTH_KEY] = trainer
    st.session_state.pop(ATTEMPTS_KEY, None)
    return trainer


def ensure_session() -> bool:
    """Refresh the access token if it is close to expiry.

    Returns False (and signs out locally) if the session can no longer be
    refreshed, so the caller can show the login page.
    """
    if not is_authenticated():
        return False
    try:
        session = get_client().auth.get_session()  # refreshes automatically when near expiry
    except Exception as exc:
        logger.info("Session refresh failed: %s", exc)
        session = None
    if session is None:
        clear_local_session()
        st.session_state["_session_expired"] = True
        return False
    return True


def clear_local_session() -> None:
    """Remove all per-user state from this browser session."""
    keep = {"nav"}
    for key in list(st.session_state.keys()):
        if key not in keep:
            del st.session_state[key]
    reset_client()


def sign_out() -> None:
    try:
        get_client().auth.sign_out()
    except Exception as exc:  # network failure should not block local sign-out
        logger.info("Remote sign-out failed: %s", exc)
    clear_local_session()


def update_display_name(new_name: str) -> str:
    trainer = current_trainer()
    if trainer is None:
        raise AuthError("Not signed in.")
    name = clean_text(new_name)
    if not 2 <= len(name) <= 120:
        raise AuthError("Name must be between 2 and 120 characters.")
    execute(
        "update your name",
        get_client().table("trainers").update({"full_name": name}).eq("trainer_id", trainer.trainer_id),
    )
    st.session_state[AUTH_KEY] = TrainerSession(trainer.user_id, trainer.email, trainer.trainer_id, name)
    return name
