"""Rendering of rule-based resume findings and the editable trainer review."""

from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from components.ui import lines_to_list, list_to_lines, note
from src.resume_analyzer import STATUS_LABELS

REVIEW_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("strengths", "Resume strengths", "One per line. Keep each point specific and supported by the resume."),
    ("gaps", "Resume gaps", "Missing or unclear information. 'Not shown in the resume' is not 'lacks the skill'."),
    ("verification_areas", "Areas requiring verification", "Claims to check during the interview."),
    ("improvements", "Suggested improvements", "Concrete actions the student can take."),
    ("interview_questions", "Interview questions based on the resume", "Use these in the resume walkthrough."),
)


def render_checklist(checklist: list[dict[str, Any]]) -> None:
    status_icon = {"present": "✅", "partial": "🟠", "missing": "⛔", "review": "🔍"}
    df = pd.DataFrame([
        {"": status_icon.get(c["status"], ""), "Checklist item": c["label"],
         "Status": STATUS_LABELS.get(c["status"], c["status"]), "Details": c["detail"]}
        for c in checklist
    ])
    st.dataframe(df, hide_index=True, width="stretch",
                 column_config={"": st.column_config.TextColumn(width="small"),
                                "Details": st.column_config.TextColumn(width="large")})


def render_rule_findings(review: dict[str, Any]) -> None:
    c1, c2, c3 = st.columns(3)
    c1.metric("Words", review["word_count"])
    c2.metric("Pages", review["page_count"] or "n/a (DOCX)")
    c3.metric("Sections detected", len(review["sections_found"]))

    render_checklist(review["checklist"])

    projects = review.get("projects") or []
    if projects:
        st.markdown("**Project clarity**")
        st.dataframe(pd.DataFrame([
            {"Project": p["title"], "Words": p["word_count"],
             "Own contribution stated": "Yes" if p["personal_contribution"] else "No",
             "Outcome stated": "Yes" if p["has_outcome"] else "No",
             "Points to improve": "; ".join(p["issues"]) or "—"}
            for p in projects
        ]), hide_index=True, width="stretch")

    align = review["role_alignment"]
    st.markdown(f"**Target-role alignment ({align['target_role']}) — evidence level: {align['evidence_level']}**")
    st.write("Mentioned in resume: " + (", ".join(align["evidence_found"]) or "—"))
    st.write("No resume evidence found for: " + (", ".join(align["no_evidence_found"]) or "—"))
    note(align["note"])

    cols = st.columns(3)
    for col, title, items in (
        (cols[0], "ATS readability", review["ats_issues"]),
        (cols[1], "Formatting (basic checks)", review["formatting_issues"]),
        (cols[2], "Dates and consistency", review["date_issues"]),
    ):
        with col:
            st.markdown(f"**{title}**")
            if items:
                for item in items:
                    st.markdown(f"- {item}")
            else:
                st.caption("No issues detected.")


def editable_review(key_prefix: str, values: dict[str, Any], disabled: bool = False) -> dict[str, Any]:
    """Text areas for the trainer to edit every review field. Returns the edited review."""
    edited: dict[str, Any] = {}
    for field, label, help_text in REVIEW_FIELDS:
        text = st.text_area(label, value=list_to_lines(values.get(field)), key=f"{key_prefix}_{field}",
                            height=150, help=help_text, disabled=disabled)
        edited[field] = lines_to_list(text)
    edited["role_alignment_summary"] = st.text_area(
        "Role alignment summary", value=values.get("role_alignment_summary", ""), key=f"{key_prefix}_alignment",
        height=90, disabled=disabled,
    ).strip()
    edited["trainer_notes"] = st.text_area(
        "Trainer notes (internal)", value=values.get("trainer_notes", ""), key=f"{key_prefix}_notes", height=90,
        disabled=disabled,
    ).strip()
    return edited
