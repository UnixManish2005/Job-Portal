"""Trainer sign-in page (no public registration)."""

from __future__ import annotations

import streamlit as st

from src.auth import AuthError, sign_in
from src.constants import APP_NAME


def render(organisation_name: str) -> None:
    _, centre, _ = st.columns([1, 1.4, 1])
    with centre:
        st.markdown("<div style='height:6vh'></div>", unsafe_allow_html=True)
        from config.settings import get_settings

        logo = get_settings().logo_path
        if logo:
            st.image(logo, width=180)
        st.markdown(f"### {APP_NAME}")
        st.caption(f"{organisation_name} · Trainer access only")
        if st.session_state.pop("_session_expired", False):
            st.info("Your session expired. Please sign in again.")
        with st.form("login", border=True):
            email = st.text_input("Email", autocomplete="username")
            password = st.text_input("Password", type="password", autocomplete="current-password")
            submitted = st.form_submit_button("Sign in", type="primary", width="stretch")
        if submitted:
            try:
                with st.spinner("Signing in…"):
                    trainer = sign_in(email, password)
                st.session_state["nav"] = "Dashboard"
                st.toast(f"Welcome, {trainer.trainer_name}")
                st.rerun()
            except AuthError as exc:
                st.error(str(exc))
        st.caption(
            "Accounts are created by your administrator. If you have forgotten your password, "
            "ask the administrator to reset it from the Supabase dashboard."
        )
