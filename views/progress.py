"""Progress tracking across mock interviews and improvement actions."""

from __future__ import annotations

from datetime import date, timedelta

import pandas as pd
import streamlit as st

from components import charts
from components.ui import (
    empty_state,
    flash,
    metric_card,
    navigate,
    page_header,
    show_flash,
    student_label,
)
from src.assessment_service import get_evidence, list_assessments
from src.auth import current_trainer
from src.constants import ACTION_STATUS_LABELS, ACTION_STATUSES, PRIORITIES
from src.database import DatabaseError
from src.feedback_service import create_action, delete_action, list_actions, update_action_status
from src.progress_tracker import (
    action_summary,
    build_history,
    criterion_change,
    improvement_summary,
    recurring_improvement_areas,
    score_progression,
    weakness_analysis,
)
from src.scoring import RUBRIC, RUBRIC_BY_KEY, WEAKNESS_THRESHOLD
from src.student_service import list_students


def render() -> None:
    page_header("Progress Tracking", "Compare mock interviews, follow weaknesses over time and manage improvement actions.")
    show_flash()
    students = list_students(limit=5000)
    if not students:
        empty_state("No students yet", "Add students and run mock interviews to track progress.")
        return
    ids = [s["student_id"] for s in students]
    preselect = st.session_state.get("pt_student_id")
    student_id = st.selectbox(
        "Student", ids, index=ids.index(preselect) if preselect in ids else None, placeholder="Choose a student",
        format_func=lambda sid: student_label(next(s for s in students if s["student_id"] == sid)), key="pt_select",
    )
    if not student_id:
        return
    st.session_state["pt_student_id"] = student_id

    assessments = list_assessments(student_id=student_id)
    history = build_history(assessments, get_evidence([a["assessment_id"] for a in assessments]))
    actions = list_actions(student_id)

    tab_scores, tab_actions, tab_timeline = st.tabs(["Scores and weaknesses", "Improvement actions", "Timeline"])
    with tab_scores:
        _scores(history, student_id)
    with tab_actions:
        _actions(student_id, actions, history)
    with tab_timeline:
        _timeline(history, actions)


def _scores(history, student_id: str) -> None:
    if not history:
        empty_state("No mock interviews yet", "Progress appears after the first assessment.")
        st.button("Start a mock interview", on_click=navigate("HR Mock Interview", iv_student_id=student_id))
        return
    s = improvement_summary(history)
    c = st.columns(4)
    with c[0]:
        metric_card("Mock interviews", s["attempts"])
    with c[1]:
        metric_card("Final score: first → latest", f"{s['first_final']} → {s['latest_final']}",
                    f"ML/DL {s['first_quiz']} → {s['latest_quiz']}" if s["latest_quiz"] else "HR + ML/DL questions")
    with c[2]:
        sign = "+" if s["change"] > 0 else ""
        metric_card("HR score change", f"{sign}{s['change']}", f"{s['first_score']} → {s['latest_score']} out of 100")
    with c[3]:
        metric_card("Category", f"{s['first_category']} → {s['latest_category']}", f"Best HR score {s['best_score']}")
    st.write("")

    if len(history) == 1:
        st.info("Only one mock interview so far. Comparisons appear after the second interview.")
    left, right = st.columns(2)
    with left:
        st.plotly_chart(charts.score_trend(history), width="stretch")
    with right:
        st.plotly_chart(charts.criterion_heatmap(history), width="stretch")
    st.plotly_chart(charts.criterion_comparison(history), width="stretch")

    st.markdown("**Score progression**")
    st.dataframe(score_progression(history), hide_index=True, width="stretch")
    st.markdown("**Category-wise change (first vs latest)**")
    st.dataframe(criterion_change(history), hide_index=True, width="stretch")

    w = weakness_analysis(history)
    st.markdown(f"**Weakness analysis** · a criterion counts as a weakness below {int(WEAKNESS_THRESHOLD * 100)}% of its maximum")
    cols = st.columns(4)
    for col, title, items, kind in (
        (cols[0], "Repeated weaknesses", w.repeated, "error"),
        (cols[1], "New weaknesses", w.new, "warning"),
        (cols[2], "Resolved weaknesses", w.resolved, "success"),
        (cols[3], "Consistent strengths", w.consistent_strengths, "info"),
    ):
        with col:
            st.markdown(f"**{title}**")
            if items:
                getattr(st, kind)("\n".join(f"- {i}" for i in items))
            else:
                st.caption("None")
    recurring = recurring_improvement_areas(history)
    if recurring:
        st.markdown("**Recurring improvement areas:** " + "; ".join(f"{name} ({n} interviews)" for name, n in recurring))


def _actions(student_id: str, actions: list[dict], history) -> None:
    summary = action_summary(actions)
    c = st.columns(3)
    with c[0]:
        metric_card("Pending", summary["pending"])
    with c[1]:
        metric_card("In progress", summary["in_progress"])
    with c[2]:
        metric_card("Completed", summary["completed"])
    st.write("")

    with st.expander("➕ Add an improvement action"):
        with st.form(f"new_action_{student_id}", clear_on_submit=True):
            desc = st.text_area("Action", max_chars=1000, placeholder="Specific, practicable action, e.g. 'Prepare two STAR stories…'")
            c1, c2, c3 = st.columns(3)
            priority = c1.selectbox("Priority", PRIORITIES, index=1, format_func=str.title)
            due = c2.date_input("Due date", value=date.today() + timedelta(days=14), min_value=date.today())
            crit = c3.selectbox("Related criterion", [None] + [c.key for c in RUBRIC],
                                format_func=lambda k: "—" if k is None else RUBRIC_BY_KEY[k].name)
            link = history[-1].assessment_id if history else None
            if st.form_submit_button("Add action", type="primary"):
                try:
                    create_action(student_id=student_id, assessment_id=link, description=desc, priority=priority,
                                  due_date=due, criterion_key=crit, trainer_id=current_trainer().trainer_id)
                    flash("Action added.")
                    st.rerun()
                except DatabaseError as exc:
                    st.error(exc.user_message)

    if not actions:
        st.caption("No improvement actions yet. Approve a feedback report to add its plan, or add actions here.")
        return
    order = {"pending": 0, "in_progress": 1, "completed": 2}
    prio = {"high": 0, "medium": 1, "low": 2}
    today = date.today().isoformat()
    for a in sorted(actions, key=lambda x: (order[x["completion_status"]], prio[x["priority"]], x.get("due_date") or "9999")):
        overdue = a["completion_status"] != "completed" and a.get("due_date") and a["due_date"] < today
        with st.container(border=True):
            top, right = st.columns([4, 2])
            crit = RUBRIC_BY_KEY[a["criterion_key"]].name if a.get("criterion_key") in RUBRIC_BY_KEY else "General"
            top.markdown(f"**{a['action_description']}**")
            top.caption(f"{a['priority'].title()} priority · {crit} · due {a.get('due_date') or '—'}"
                        + (" · ⚠️ overdue" if overdue else ""))
            with right:
                status = st.selectbox("Status", ACTION_STATUSES, index=ACTION_STATUSES.index(a["completion_status"]),
                                      format_func=ACTION_STATUS_LABELS.get, key=f"st_{a['action_id']}")
            evidence = st.text_input("Completion evidence", value=a.get("completion_evidence") or "",
                                     key=f"ev_{a['action_id']}", max_chars=2000,
                                     placeholder="What the student did / showed (e.g. shared three written STAR stories)")
            b1, b2 = st.columns([1, 1])
            if b1.button("Update", key=f"up_{a['action_id']}"):
                try:
                    update_action_status(a["action_id"], status, evidence)
                    flash("Action updated.")
                    st.rerun()
                except DatabaseError as exc:
                    st.error(exc.user_message)
            if b2.button("Delete", key=f"del_{a['action_id']}"):
                st.session_state[f"_confirm_action_{a['action_id']}"] = True
            if st.session_state.get(f"_confirm_action_{a['action_id']}"):
                st.warning("Delete this action permanently?")
                y, n = st.columns(2)
                if y.button("Yes, delete", key=f"y_{a['action_id']}", type="primary"):
                    try:
                        delete_action(a["action_id"])
                        st.session_state.pop(f"_confirm_action_{a['action_id']}", None)
                        flash("Action deleted.")
                        st.rerun()
                    except DatabaseError as exc:
                        st.error(exc.user_message)
                if n.button("Cancel", key=f"n_{a['action_id']}"):
                    st.session_state.pop(f"_confirm_action_{a['action_id']}", None)
                    st.rerun()


def _timeline(history, actions: list[dict]) -> None:
    events = []
    for r in history:
        quiz = f", ML/DL {r.quiz_correct}/{r.quiz_total}" if r.quiz_total else ""
        events.append((r.assessment_date, "Mock interview",
                       f"{r.label}: final {r.final_label} (HR {r.total_score}/100{quiz}) — Category {r.readiness_category}"))
    for a in actions:
        events.append((str(a["created_at"])[:10], "Action set", a["action_description"]))
        if a.get("completed_at"):
            events.append((str(a["completed_at"])[:10], "Action completed", a["action_description"]))
    if not events:
        empty_state("Nothing yet", "Assessments and improvement actions will appear here in date order.")
        return
    st.dataframe(pd.DataFrame(sorted(events, key=lambda e: e[0], reverse=True), columns=["Date", "Event", "Details"]),
                 hide_index=True, width="stretch")
