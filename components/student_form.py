"""Add / edit student form."""

from __future__ import annotations

from datetime import date
from typing import Any

import streamlit as st

from src.constants import TARGET_ROLES
from src.validators import StudentInput, ValidationError, validate_student


def student_form(key: str, existing: dict[str, Any] | None = None) -> StudentInput | None:
    """Render the student form. Returns validated input on submit, else None."""
    existing = existing or {}
    this_year = date.today().year
    years = list(range(this_year - 10, this_year + 7))
    default_year = int(existing.get("graduation_year") or this_year)
    role = existing.get("target_role") or TARGET_ROLES[0]

    with st.form(key, clear_on_submit=not existing):
        c1, c2 = st.columns(2)
        full_name = c1.text_input("Full name *", value=existing.get("full_name", ""), max_chars=120)
        email = c2.text_input("Email *", value=existing.get("email", ""), max_chars=254)
        c3, c4 = st.columns(2)
        phone = c3.text_input("Contact number (optional)", value=existing.get("phone") or "", max_chars=20,
                              help="Digits, spaces, brackets, '-' and a leading '+'.")
        target_role = c4.selectbox("Target job role *", TARGET_ROLES, index=TARGET_ROLES.index(role) if role in TARGET_ROLES else 0)
        c5, c6, c7 = st.columns([2, 2, 1])
        college = c5.text_input("College / institute *", value=existing.get("college", ""), max_chars=200)
        course = c6.text_input("Degree / course *", value=existing.get("course", ""), max_chars=120,
                               placeholder="e.g. MCA, B.Tech CSE, BSc CS")
        graduation_year = c7.selectbox("Graduation year *", years,
                                       index=years.index(default_year) if default_year in years else years.index(this_year))
        notes = st.text_area("Notes (optional, max 1000 characters)", value=existing.get("notes") or "", max_chars=1000,
                             help="Training-related notes only. Do not record sensitive personal information.")
        consent = st.checkbox(
            "The student has agreed to their details, resume and assessment records being stored for training purposes. *",
            value=bool(existing.get("consent_recorded")),
        )
        st.caption("Only collect what is needed. Do not record date of birth, address, caste, religion, health or family details.")
        submitted = st.form_submit_button("Save student" if existing else "Add student", type="primary")

    if not submitted:
        return None
    try:
        return validate_student({
            "full_name": full_name, "email": email, "phone": phone, "college": college, "course": course,
            "graduation_year": graduation_year, "target_role": target_role, "consent_recorded": consent, "notes": notes,
        })
    except ValidationError as exc:
        st.error("Please fix the following:\n\n" + "\n".join(f"- {e}" for e in exc.errors))
        return None
