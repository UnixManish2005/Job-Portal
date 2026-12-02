"""AI-assisted resume screening with trainer verification."""

from __future__ import annotations

from dataclasses import asdict

import streamlit as st

from components.resume_review import editable_review, render_rule_findings
from components.ui import empty_state, flash, navigate, note, page_header, show_flash, status_badge, student_label
from config.settings import get_settings
from src.ai_client import AIUnavailableError, get_ai_client
from src.auth import current_trainer
from src.database import DatabaseError
from src.resume_analyzer import (
    ExtractionResult,
    ai_review_resume,
    analyse_resume,
    build_editable_review,
)
from src.student_service import (
    get_resume,
    get_student,
    list_resume_reviews,
    list_resumes,
    list_students,
    save_resume_review,
)


def render() -> None:
    page_header("Resume Screening",
                "Rule-based checklist plus optional AI suggestions. You review, edit and approve the final review.")
    show_flash()
    settings = get_settings()

    students = list_students(limit=5000)
    if not students:
        empty_state("No students yet", "Add a student and upload a resume first.")
        st.button("Go to Students", on_click=navigate("Students"))
        return
    ids = [s["student_id"] for s in students]
    preselect = st.session_state.get("rs_student_id")
    student_id = st.selectbox(
        "Student", ids, index=ids.index(preselect) if preselect in ids else None,
        format_func=lambda sid: student_label(next(s for s in students if s["student_id"] == sid)),
        placeholder="Choose a student", key="rs_student_select",
    )
    if not student_id:
        return
    st.session_state["rs_student_id"] = student_id
    student = get_student(student_id)

    resumes = list_resumes(student_id)
    if not resumes:
        empty_state("No resume uploaded", "Upload a PDF or DOCX resume from the student's profile.")
        st.button("Open student profile", on_click=navigate("Students", selected_student_id=student_id))
        return

    resume_id = st.selectbox(
        "Resume", [r["resume_id"] for r in resumes],
        format_func=lambda rid: next(f"{r['file_name']} · uploaded {str(r['uploaded_at'])[:10]}" for r in resumes if r["resume_id"] == rid),
        key=f"rs_resume_{student_id}",
    )
    resume = get_resume(resume_id)
    reviews = [r for r in list_resume_reviews(student_id) if r["resume_id"] == resume_id]
    existing = reviews[0] if reviews else None

    # Rule-based analysis (re-computed from stored text; cheap and deterministic).
    extraction = ExtractionResult(
        text=resume.get("extracted_text") or "",
        file_type="pdf" if resume["mime_type"] == "application/pdf" else "docx",
        page_count=resume.get("page_count") or 0,
        has_text_layer=len(resume.get("extracted_text") or "") >= 50,
    )
    rule_review = analyse_resume(extraction, student["target_role"], student["graduation_year"])
    rule_dict = rule_review.to_dict()

    if existing:
        st.markdown(f"Existing review: {status_badge(existing['status'])} · last updated "
                    f"{str(existing['updated_at'])[:16].replace('T', ' ')}", unsafe_allow_html=True)

    tab_findings, tab_review, tab_text = st.tabs(["1. Automated checklist", "2. Trainer review", "Extracted text"])
    with tab_findings:
        if not extraction.has_text_layer:
            st.warning("Very little text was extracted. The resume may be a scanned image — ATS cannot read it either.")
        render_rule_findings(rule_dict)
        note("Automated checks are a starting point. They do not score the student and do not judge technical skill.")

    with tab_text:
        st.text_area("Extracted resume text", extraction.text, height=420, disabled=True)

    with tab_review:
        state_key = f"rs_draft_{resume_id}"
        ai_key = f"rs_ai_{resume_id}"
        warnings_key = f"rs_ai_warn_{resume_id}"
        version_key = f"rs_ver_{resume_id}"
        if state_key not in st.session_state:
            st.session_state[state_key] = (existing or {}).get("final_review") or build_editable_review(rule_review, None)
            st.session_state[version_key] = 0

        c1, c2 = st.columns([2, 3])
        if settings.ai_enabled:
            if c1.button("Generate AI suggestions", type="primary"):
                client = get_ai_client(settings)
                try:
                    with st.spinner("Asking the AI for a draft review…"):
                        ai_review, ai_warnings = ai_review_resume(client, extraction.text, rule_review, student["full_name"])
                    st.session_state[ai_key] = ai_review.model_dump()
                    st.session_state[warnings_key] = ai_warnings
                    st.session_state[state_key] = build_editable_review(rule_review, ai_review)
                    st.session_state[version_key] += 1
                    st.rerun()
                except AIUnavailableError as exc:
                    st.error(str(exc))
            c2.caption(f"AI: {settings.ai_label}. Contact details and the student's name are removed before "
                       "the text is sent. Suggestions are drafts until you approve them.")
            if settings.ai_provider.free_tier_note:
                c2.caption(settings.ai_provider.free_tier_note)
        else:
            c1.info("AI is not configured — using rule-based suggestions only.")

        if st.button("Reset to automated suggestions"):
            st.session_state[state_key] = build_editable_review(rule_review, None)
            st.session_state.pop(ai_key, None)
            st.session_state[version_key] += 1
            st.rerun()

        for w in st.session_state.get(warnings_key, []):
            st.warning(w)
        if st.session_state.get(ai_key):
            st.caption("🟡 AI-generated content below is a DRAFT. Edit anything that is inaccurate before approving.")

        edited = editable_review(f"rs_{resume_id}_{st.session_state[version_key]}", st.session_state[state_key])
        st.session_state[state_key] = edited

        confirm = st.checkbox("I have reviewed these points against the resume and edited anything that was inaccurate.",
                              key=f"rs_confirm_{resume_id}")
        s1, s2 = st.columns(2)
        ai_draft = st.session_state.get(ai_key) or (existing or {}).get("ai_draft")
        common = dict(
            review_id=existing["review_id"] if existing else None, resume_id=resume_id, student_id=student_id,
            target_role=student["target_role"], checklist=[asdict(c) for c in rule_review.checklist],
            ai_draft=ai_draft, ai_model=settings.ai_model if ai_draft else None, final_review=edited,
            trainer_id=current_trainer().trainer_id,
        )
        if s1.button("Save as draft"):
            try:
                save_resume_review(**common, approve=False)
                flash("Resume review saved as a draft.")
                st.rerun()
            except DatabaseError as exc:
                st.error(exc.user_message)
        if s2.button("Approve review", type="primary", disabled=not confirm):
            try:
                save_resume_review(**common, approve=True)
                flash("Resume review approved. It can now be linked to a mock interview and feedback report.")
                st.rerun()
            except DatabaseError as exc:
                st.error(exc.user_message)
