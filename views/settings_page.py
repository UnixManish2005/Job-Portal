"""Settings: profile, question bank, rubric reference, AI status and data privacy."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import streamlit as st

from components.ui import flash, page_header, show_flash
from config.settings import get_settings
from src.auth import AuthError, current_trainer, update_display_name
from src.database import DatabaseError
from src.scoring import BAND_LABELS, FAIRNESS_REMINDERS, READINESS_CATEGORIES, RUBRIC

PRIVACY_DOC = Path(__file__).resolve().parents[1] / "docs" / "DATA_PRIVACY.md"


def render() -> None:
    page_header("Settings", "Your profile, the question bank, the scoring rubric and data-privacy guidance.")
    show_flash()
    tab_profile, tab_questions, tab_rubric, tab_ai, tab_privacy = st.tabs(
        ["Profile", "Question bank", "Scoring rubric", "AI assistance", "Data privacy"])
    with tab_profile:
        _profile()
    with tab_questions:
        _questions()
    with tab_rubric:
        _rubric()
    with tab_ai:
        _ai()
    with tab_privacy:
        st.markdown(PRIVACY_DOC.read_text(encoding="utf-8") if PRIVACY_DOC.exists() else "See docs/DATA_PRIVACY.md.")


def _profile() -> None:
    trainer = current_trainer()
    st.write(f"Signed in as **{trainer.email}**")
    with st.form("profile"):
        name = st.text_input("Display name", value=trainer.trainer_name, max_chars=120)
        if st.form_submit_button("Save"):
            try:
                update_display_name(name)
                flash("Name updated.")
                st.rerun()
            except (AuthError, DatabaseError) as exc:
                st.error(getattr(exc, "user_message", str(exc)))
    st.caption("To change your password or email, ask your administrator. New trainers are added by an administrator only.")


def _questions() -> None:
    from src.interview_engine import STAGES, core_questions, default_question_bank, questions_by_stage

    st.markdown("Every mock interview uses the **same 8 questions**, in this order, so results are consistent and "
                "comparable between students and trainers. Communication, professionalism and etiquette are observed "
                "throughout the interview.")
    grouped = questions_by_stage(core_questions(default_question_bank()))
    number = 0
    for stage in STAGES:
        st.markdown(f"**{stage.title}** · {stage.start_min}–{stage.end_min} min")
        for q in grouped[stage.key]:
            number += 1
            st.markdown(f"{number}. {q.text}")
            st.caption(f"Look for: {q.guidance}")
    st.caption("To change the question set, a developer edits CORE_QUESTION_TEXTS in src/question_bank.py "
               "(see README → Updating the application).")

    from src.technical_bank import QUESTIONS, TOPICS

    st.markdown(f"**The {len(QUESTIONS)} ML/DL questions** (asked in the same interview, same order for every student)")
    st.caption("The trainer reads each question and its options aloud and ticks the student's answer. "
               "1 mark per correct answer, added to the HR score: final score out of 115.")
    for n, q in enumerate(QUESTIONS, start=1):
        st.markdown(f"{n}. {q.text}  \n<span style='color:#6B7280;font-size:.85rem'>{TOPICS[q.topic].name} · "
                    f"answer: {q.options[q.answer]}</span>", unsafe_allow_html=True)


def _rubric() -> None:
    from src.scoring import FINAL_SCORE_FORMULA

    st.info(FINAL_SCORE_FORMULA + ". The readiness category (A–D) is based on the HR score out of 100.")
    st.dataframe(pd.DataFrame([{"Criterion": c.name, "Maximum": c.max_score, "Description": c.description} for c in RUBRIC]
                              + [{"Criterion": "Total", "Maximum": 100, "Description": ""}]),
                 hide_index=True, width="stretch")
    for c in RUBRIC:
        with st.expander(f"{c.name} — scoring guidance"):
            for band, (low, high) in c.band_ranges().items():
                span = f"{low}" if low == high else f"{low}–{high}"
                st.markdown(f"**{BAND_LABELS[band]} ({span})** — {c.band_descriptors[band]}")
            st.markdown("**Look for:** " + "; ".join(c.look_for))
    st.markdown("**Readiness categories**")
    st.dataframe(pd.DataFrame([{"Score": f"{r.min_score}–{r.max_score}", "Category": r.code, "Interpretation": r.label,
                                "Reassessment": r.reassessment} for r in READINESS_CATEGORIES]),
                 hide_index=True, width="stretch")
    st.markdown("**Fairness reminders**")
    for reminder in FAIRNESS_REMINDERS:
        st.markdown(f"- {reminder}")


def _ai() -> None:
    from config.settings import AI_PROVIDERS

    settings = get_settings()
    if settings.ai_enabled:
        st.success(f"AI assistance is enabled: {settings.ai_label}.")
        if settings.ai_provider.free_tier_note:
            st.info(settings.ai_provider.free_tier_note)
    else:
        st.info("AI assistance is off. Every feature works without it, using drafts built from your notes.")
    st.markdown("**Supported providers** (set `AI_PROVIDER` and `AI_API_KEY` in the app secrets):")
    st.dataframe([{"AI_PROVIDER": p.key, "Service": p.label, "Default model": p.default_model,
                   "Key from": {"gemini": "aistudio.google.com", "groq": "console.groq.com",
                                "openai": "platform.openai.com"}[p.key]} for p in AI_PROVIDERS.values()],
                 hide_index=True, width="stretch")
    st.markdown(
        "- AI drafts resume reviews and feedback wording only. It **never** sets or changes scores.\n"
        "- Student names, email addresses and phone numbers are removed before text is sent.\n"
        "- AI suggestions are labelled as drafts and must be reviewed and approved by a trainer.\n"
        "- AI evidence that cannot be found in the resume or your notes is flagged for verification."
    )
