"""Assessment history: filter, inspect and (for the conducting trainer) delete."""

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from components.report_download import pdf_download_button
from src.analytics import final_label, quiz_label
from components.ui import (
    category_badge,
    category_label,
    confirm_destructive,
    empty_state,
    flash,
    navigate,
    page_header,
    show_flash,
)
from src.assessment_service import delete_assessment, get_assessment_bundle, list_assessments
from src.auth import current_trainer
from src.constants import TARGET_ROLES
from src.database import DatabaseError
from src.feedback_service import list_reports
from src.question_bank import QUESTION_CATEGORIES, STAR_ELEMENTS
from src.scoring import RUBRIC_BY_KEY, READINESS_CATEGORIES


def render() -> None:
    page_header("Assessment History", "Every mock interview is kept as a permanent record; scores cannot be edited.")
    show_flash()
    assessments = list_assessments(limit=5000)
    if not assessments:
        empty_state("No assessments yet", "Completed HR mock interviews will appear here.")
        return

    reports = {r["assessment_id"]: r for r in list_reports()}
    c1, c2, c3, c4 = st.columns([2, 1.5, 1.5, 2])
    search = c1.text_input("Student name or ID", key="ah_search")
    role = c2.selectbox("Role", ["All", *TARGET_ROLES], key="ah_role")
    cats = c3.multiselect("Category", [c.code for c in READINESS_CATEGORIES], key="ah_cat")
    default_from = min(date.fromisoformat(str(a["assessment_date"])) for a in assessments)
    period = c4.date_input("Date range", value=(default_from, date.today()), key="ah_dates")
    only_student = st.session_state.get("ah_student_id")

    def keep(a: dict) -> bool:
        s = a.get("students") or {}
        if only_student and a["student_id"] != only_student:
            return False
        if search and search.lower() not in f"{s.get('full_name', '')} {s.get('student_code', '')}".lower():
            return False
        if role != "All" and a["target_role"] != role:
            return False
        if cats and a["readiness_category"] not in cats:
            return False
        if isinstance(period, tuple) and len(period) == 2:
            d = date.fromisoformat(str(a["assessment_date"]))
            if not (period[0] <= d <= period[1]):
                return False
        return True

    rows = [a for a in assessments if keep(a)]
    if only_student:
        st.info("Showing one student's assessments.")
        st.button("Show all students", on_click=lambda: st.session_state.pop("ah_student_id", None))
    if not rows:
        empty_state("No matching assessments", "Change the filters to see more.")
        return

    df = pd.DataFrame([{
        "Date": a["assessment_date"],
        "Student": (a.get("students") or {}).get("full_name", ""),
        "Student ID": (a.get("students") or {}).get("student_code", ""),
        "Mock #": a["attempt_number"],
        "Role": a["target_role"],
        "Final score": final_label(a),
        "HR /100": a["total_score"],
        "ML/DL": quiz_label(a),
        "Category": category_label(a["readiness_category"]),
        "Report": (reports.get(a["assessment_id"]) or {}).get("status", "not started").replace("_", " ").title(),
        "Trainer": (a.get("trainers") or {}).get("full_name", ""),
    } for a in rows])
    st.caption(f"{len(rows)} assessment(s). Select a row for details.")
    event = st.dataframe(df, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                         key="history_table",
                         column_config={"HR /100": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d")})
    st.download_button("Download table (CSV)", df.to_csv(index=False).encode("utf-8"),
                       file_name=f"assessment_history_{date.today()}.csv", mime="text/csv")
    selected = event.selection.rows if event and hasattr(event, "selection") else []
    if selected:
        _details(rows[selected[0]]["assessment_id"])


def _details(assessment_id: str) -> None:
    bundle = get_assessment_bundle(assessment_id)
    a, student = bundle["assessment"], bundle["student"]
    st.divider()
    st.markdown(f"### {student.get('full_name', '')} · Mock interview {a['attempt_number']}")
    st.markdown(f"{category_badge(a['readiness_category'])} &nbsp; **Final {final_label(a)}** "
                f"(HR {a['total_score']}/100 + ML/DL {quiz_label(a)}) · "
                f"{a['assessment_date']} · {a['target_role']} · conducted by {(a.get('trainers') or {}).get('full_name', '')}"
                + (f" · {a['duration_minutes']} min" if a.get("duration_minutes") else ""), unsafe_allow_html=True)
    b1, b2, b3 = st.columns(3)
    b1.button("Open feedback report", type="primary", on_click=navigate("Feedback Reports", fr_assessment_id=assessment_id))
    b2.button("Student progress", on_click=navigate("Progress Tracking", pt_student_id=a["student_id"]))
    with b3:
        report = next((r for r in list_reports() if r["assessment_id"] == assessment_id), None)
        pdf_download_button(assessment_id, (report or {}).get("status"), key="history")

    evidence = sorted(bundle["evidence"], key=lambda e: RUBRIC_BY_KEY[e["criterion_key"]].display_order)
    st.dataframe(pd.DataFrame([{
        "Criterion": RUBRIC_BY_KEY[e["criterion_key"]].name, "Score": f"{e['score']} / {e['maximum_score']}",
        "Observation": e.get("observation") or "—", "Evidence": e.get("candidate_evidence") or "—",
    } for e in evidence]), hide_index=True, width="stretch")

    if a.get("quiz_responses"):
        with st.expander(f"ML/DL answers ({quiz_label(a)} correct)"):
            for n, r in enumerate(a["quiz_responses"], start=1):
                icon = "✅" if r.get("is_correct") else "❌"
                st.markdown(f"{icon} **{n}. {r.get('question', '')}**  \n"
                            f"Answer given: {r.get('chosen') or '— (no answer)'}  \nCorrect answer: {r.get('correct_option', '')}")

    if a.get("overall_notes"):
        st.markdown("**Overall notes**")
        st.write(a["overall_notes"])
    if a.get("technical_note"):
        st.caption(a["technical_note"])

    if bundle["answers"]:
        st.markdown("**Question notes**")
        for ans in bundle["answers"]:
            with st.expander(f"{QUESTION_CATEGORIES.get(ans['question_category'], '')}: {ans['question_text']}"):
                for field, label in (("candidate_response_notes", "Response"), ("positive_observations", "Positive"),
                                     ("improvement_observations", "To improve"), ("follow_up_questions", "Follow-up"),
                                     ("trainer_comments", "Comments")):
                    if ans.get(field):
                        st.markdown(f"**{label}:** {ans[field]}")
                if ans.get("star_elements"):
                    shown = [s for s in STAR_ELEMENTS if s in ans["star_elements"]]
                    st.caption("STAR elements shown: " + ", ".join(shown))

    trainer = current_trainer()
    if trainer and a["trainer_id"] == trainer.trainer_id:
        with st.expander("Delete this assessment"):
            st.write("Only delete an assessment that was recorded in error. The student's other assessments are kept, "
                     "but mock interview numbers are not renumbered.")
            if confirm_destructive(f"del_assessment_{assessment_id}", "Delete assessment…",
                                   "This permanently deletes the assessment, its notes and its feedback report."):
                try:
                    delete_assessment(assessment_id)
                    flash("Assessment deleted.")
                    st.rerun()
                except DatabaseError as exc:
                    st.error(exc.user_message)
