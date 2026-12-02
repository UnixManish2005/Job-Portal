"""Student Job Readiness Assessment Portal — Streamlit entry point.

Run locally:   streamlit run app.py
"""

from __future__ import annotations

import logging

import streamlit as st

from src.constants import APP_NAME

st.set_page_config(page_title=APP_NAME, page_icon="🎯", layout="wide", initial_sidebar_state="expanded")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

# The app is tested with the versions pinned in requirements.txt. Older Streamlit
# releases (for example the one bundled with Anaconda) lack options it uses.
MIN_STREAMLIT = (1, 68)


def _version_tuple(text: str) -> tuple[int, ...]:
    parts = []
    for piece in text.split(".")[:2]:
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits or 0))
    return tuple(parts)


if _version_tuple(st.__version__) < MIN_STREAMLIT:
    st.error(
        f"This app needs Streamlit {'.'.join(map(str, MIN_STREAMLIT))} or newer, but Streamlit {st.__version__} "
        "is running. Install the project's requirements in a fresh environment and start the app from it:"
    )
    st.code(
        "conda create -n jobportal python=3.13 -y\n"
        "conda activate jobportal\n"
        "pip install -r requirements.txt\n"
        "streamlit run app.py",
        language="bash",
    )
    st.stop()

from components.ui import apply_styles  # noqa: E402
from config.settings import ConfigurationError, get_settings, missing_required_settings  # noqa: E402

PAGES = (
    "Dashboard",
    "Students",
    "Resume Screening",
    "HR Mock Interview",
    "Assessment History",
    "Feedback Reports",
    "Progress Tracking",
    "Settings",
)
ICONS = {
    "Dashboard": "📊", "Students": "👥", "Resume Screening": "📄", "HR Mock Interview": "🎤",
    "Assessment History": "🗂️", "Feedback Reports": "📝", "Progress Tracking": "📈", "Settings": "⚙️",
}


def _setup_help(problem: str) -> None:
    st.title(APP_NAME)
    st.error(problem)
    st.markdown(
        "**Setup required.** Add these values to `.streamlit/secrets.toml` (local) or the app's "
        "**Secrets** panel on Streamlit Community Cloud:\n\n"
        "```toml\nSUPABASE_URL = \"https://YOUR-PROJECT.supabase.co\"\n"
        "SUPABASE_ANON_KEY = \"your-anon-or-publishable-key\"\n"
        "AI_PROVIDER = \"gemini\"          # optional: gemini (free tier), groq (free plan), openai\n"
        "AI_API_KEY = \"\"               # optional; leave empty to run without AI\n"
        "ORGANISATION_NAME = \"Your Training Organisation\"\n```\n\n"
        "Never use the Supabase service-role key in this app. See README.md for the full setup guide."
    )


def _render_page(page: str) -> None:
    from views import (
        dashboard,
        history,
        mock_interview,
        progress,
        reports,
        resume_screening,
        settings_page,
        students,
    )

    {
        "Dashboard": dashboard.render,
        "Students": students.render,
        "Resume Screening": resume_screening.render,
        "HR Mock Interview": mock_interview.render,
        "Assessment History": history.render,
        "Feedback Reports": reports.render,
        "Progress Tracking": progress.render,
        "Settings": settings_page.render,
    }[page]()


def main() -> None:
    missing = missing_required_settings()
    if missing:
        _setup_help("Missing configuration: " + ", ".join(missing))
        return
    try:
        settings = get_settings()
    except ConfigurationError as exc:
        _setup_help(str(exc))
        return

    apply_styles()
    if settings.logo_path:
        st.logo(settings.logo_path, size="large")

    from src import auth
    from src.database import DatabaseError

    if not auth.is_authenticated():
        from views import login

        login.render(settings.organisation_name)
        return
    if not auth.ensure_session():
        st.rerun()

    trainer = auth.current_trainer()

    # Page changes requested during a run are applied here, before the radio exists.
    if "_pending_nav" in st.session_state:
        st.session_state["nav"] = st.session_state.pop("_pending_nav")
    if st.session_state.get("nav") not in PAGES:
        st.session_state["nav"] = "Dashboard"

    with st.sidebar:
        st.markdown(f'<div class="jr-brand">{APP_NAME}</div>', unsafe_allow_html=True)
        st.caption(settings.organisation_name)
        st.radio("Navigation", PAGES, key="nav", format_func=lambda p: f"{ICONS[p]}  {p}", label_visibility="collapsed")
        st.divider()
        st.markdown(f'<div class="jr-user">Signed in as<br><b>{trainer.trainer_name}</b><br>{trainer.email}</div>',
                    unsafe_allow_html=True)
        st.caption("AI assistance: " + settings.ai_label)
        if st.button("Sign out", width="stretch"):
            auth.sign_out()
            st.rerun()
        st.caption("Final score = HR interview /100 + ML/DL questions /15 = /115. Category from the HR score.")

    try:
        _render_page(st.session_state["nav"])
    except DatabaseError as exc:
        if exc.code in {"PGRST301", "PGRST303"}:
            auth.clear_local_session()
            st.session_state["_session_expired"] = True
            st.rerun()
        st.error(exc.user_message)
        if exc.code == "42501":
            st.caption("If this keeps happening, ask an administrator to check that your trainer account is active.")


main()
