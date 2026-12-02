"""Dashboard: headline metrics, readiness distribution and recent activity."""

from __future__ import annotations

from collections import defaultdict

import pandas as pd
import streamlit as st

from components import charts
from components.ui import category_label, empty_state, metric_card, navigate, page_header
from src.analytics import compute_dashboard_metrics, final_label, latest_per_student, quiz_label
from src.assessment_service import list_assessments, list_drafts
from src.auth import current_trainer
from src.student_service import list_students


def render() -> None:
    page_header("Dashboard", "Job-readiness overview. Final score = HR interview (/100) + ML/DL questions (/15) = /115.")
    students = list_students(limit=5000)
    assessments = list_assessments(limit=5000)
    m = compute_dashboard_metrics(students, assessments)

    row1 = st.columns(3)
    with row1[0]:
        metric_card("Registered students", m.total_students)
    with row1[1]:
        metric_card("HR mock interviews completed", m.total_assessments)
    with row1[2]:
        metric_card("Students assessed", m.students_assessed,
                    f"{m.total_students - m.students_assessed} not yet assessed" if m.total_students else "")
    st.write("")
    row2 = st.columns(4)
    with row2[0]:
        metric_card("Interview-ready (A)", m.interview_ready, "Category from the HR score, latest interview")
    with row2[1]:
        metric_card("Requiring improvement (C/D)", m.requiring_improvement, f"{m.nearly_ready} nearly ready (B)")
    with row2[2]:
        metric_card("Average HR score", "—" if m.average_score is None else f"{m.average_score:.1f} / 100",
                    "Latest interview per student")
    with row2[3]:
        metric_card("Average ML/DL marks", "—" if m.average_quiz is None else f"{m.average_quiz:.1f} / {m.quiz_max}",
                    "Latest interview per student")
    st.write("")
    if not assessments:
        empty_state("No mock interviews yet",
                    "Add students, screen their resumes and run the first HR mock interview to see analytics here.")
        c1, c2 = st.columns(2)
        c1.button("Add a student", on_click=navigate("Students"), type="primary")
        c2.button("Start a mock interview", on_click=navigate("HR Mock Interview"))
        return

    latest = latest_per_student(assessments)
    left, right = st.columns(2)
    with left:
        st.plotly_chart(charts.category_distribution(m.latest_category_counts), width="stretch")
    with right:
        st.plotly_chart(charts.score_histogram([int(a["total_score"]) for a in latest.values()],
                                               "Latest HR score distribution"), width="stretch")

    by_role: dict[str, list[float]] = defaultdict(list)
    for a in latest.values():
        by_role[a["target_role"]].append(int(a["total_score"]))
    if len(by_role) > 1:
        st.plotly_chart(charts.role_breakdown(
            [{"role": r, "average": sum(v) / len(v), "count": len(v)} for r, v in by_role.items()]), width="stretch")

    st.subheader("Recent assessments")
    recent = assessments[:10]
    st.dataframe(pd.DataFrame([{
        "Date": a["assessment_date"],
        "Student": (a.get("students") or {}).get("full_name", ""),
        "Student ID": (a.get("students") or {}).get("student_code", ""),
        "Mock #": a["attempt_number"],
        "Target role": a["target_role"],
        "Final score": final_label(a),
        "HR /100": a["total_score"],
        "ML/DL": quiz_label(a),
        "Category": category_label(a["readiness_category"]),
        "Trainer": (a.get("trainers") or {}).get("full_name", ""),
    } for a in recent]), hide_index=True, width="stretch",
        column_config={"HR /100": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%d")})

    trainer = current_trainer()
    drafts = list_drafts(trainer.trainer_id) if trainer else []
    if drafts:
        st.subheader("Your interviews in progress")
        for d in drafts:
            s = d.get("students") or {}
            c1, c2 = st.columns([4, 1])
            c1.write(f"{s.get('full_name', '')} · {s.get('student_code', '')} — last saved {str(d['updated_at'])[:16].replace('T', ' ')}")
            c2.button("Resume", key=f"resume_{d['student_id']}",
                      on_click=navigate("HR Mock Interview", iv_student_id=d["student_id"]))
