"""Student management: list, search, filter, add, edit, profile, resumes, delete."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from components import charts
from components.report_download import pdf_download_button
from components.student_form import student_form
from components.ui import (
    category_label,
    confirm_destructive,
    empty_state,
    flash,
    navigate,
    page_header,
    show_flash,
    status_badge,
)
from config.settings import get_settings
from src.assessment_service import get_evidence, list_assessments
from src.auth import current_trainer
from src.constants import ACTION_STATUS_LABELS, TARGET_ROLES
from src.database import DatabaseError
from src.feedback_service import list_actions, list_reports
from src.analytics import final_label, quiz_label
from src.progress_tracker import build_history
from src.resume_analyzer import ResumeFileError
from src.student_service import (
    create_student,
    delete_resume,
    delete_student,
    download_resume,
    get_student,
    list_resumes,
    list_students,
    update_student,
    upload_resume,
)


def render() -> None:
    page_header("Students", "Register students, upload resumes and view each student's history.")
    show_flash()
    selected = st.session_state.get("selected_student_id")
    if selected:
        _profile(selected)
        return

    tab_list, tab_add = st.tabs(["All students", "Add student"])
    with tab_add:
        _add_student()
    with tab_list:
        _student_list()


def _add_student() -> None:
    data = student_form("add_student_form")
    if data:
        trainer = current_trainer()
        try:
            student = create_student(data, trainer.trainer_id)
        except DatabaseError as exc:
            st.error(exc.user_message)
            return
        flash(f"Added {student['full_name']} ({student['student_code']}).")
        st.session_state["selected_student_id"] = student["student_id"]
        st.rerun()


def _student_list() -> None:
    c1, c2 = st.columns([3, 2])
    search = c1.text_input("Search", placeholder="Name, email, student ID or college", key="student_search")
    role = c2.selectbox("Target role", ["All roles", *TARGET_ROLES], key="student_role_filter")
    students = list_students(search, None if role == "All roles" else role)
    if not students:
        empty_state("No students found", "Add a student or change the search and filter.")
        return

    assessments = list_assessments(limit=5000)
    latest: dict[str, dict] = {}
    counts: dict[str, int] = {}
    for a in assessments:
        counts[a["student_id"]] = counts.get(a["student_id"], 0) + 1
        if a["student_id"] not in latest or a["attempt_number"] > latest[a["student_id"]]["attempt_number"]:
            latest[a["student_id"]] = a

    df = pd.DataFrame([{
        "Student ID": s["student_code"],
        "Name": s["full_name"],
        "Target role": s["target_role"],
        "College": s["college"],
        "Course": s["course"],
        "Grad. year": s["graduation_year"],
        "Interviews": counts.get(s["student_id"], 0),
        "Latest final score": final_label(latest[s["student_id"]]) if s["student_id"] in latest else "—",
        "Latest category": category_label(latest[s["student_id"]]["readiness_category"]) if s["student_id"] in latest else "Not assessed",
        "Registered": str(s["created_at"])[:10],
    } for s in students])
    st.caption(f"{len(students)} student(s). Select a row to open the profile.")
    event = st.dataframe(df, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row",
                         key="students_table")
    rows = event.selection.rows if event and hasattr(event, "selection") else []
    if rows:
        st.session_state["selected_student_id"] = students[rows[0]]["student_id"]
        st.rerun()


def _profile(student_id: str) -> None:
    student = get_student(student_id)
    if student is None:
        st.session_state.pop("selected_student_id", None)
        st.warning("This student no longer exists.")
        st.button("Back to students")
        return

    st.button("← All students", on_click=lambda: st.session_state.pop("selected_student_id", None))
    st.markdown(f"### {student['full_name']}  ·  {student['student_code']}")
    st.caption(f"{student['target_role']} · {student['course']}, {student['college']} ({student['graduation_year']}) · "
               f"{student['email']}" + (f" · {student['phone']}" if student.get("phone") else "")
               + f" · Registered {str(student['created_at'])[:10]}")
    if not student.get("consent_recorded"):
        st.warning("Consent to store this student's data has not been recorded. Edit the profile to record it.")

    a1, a2, a3 = st.columns(3)
    a1.button("Screen resume", on_click=navigate("Resume Screening", rs_student_id=student_id), width="stretch")
    a2.button("Start HR mock interview", type="primary", width="stretch",
              on_click=navigate("HR Mock Interview", iv_student_id=student_id))
    a3.button("View progress", on_click=navigate("Progress Tracking", pt_student_id=student_id), width="stretch")

    tab_hist, tab_resume, tab_edit, tab_delete = st.tabs(["Assessment history", "Resumes", "Edit details", "Delete"])

    with tab_hist:
        assessments = list_assessments(student_id=student_id)
        if not assessments:
            empty_state("No assessments yet", "Run an HR mock interview to start tracking this student's readiness.")
        else:
            history = build_history(assessments, get_evidence([a["assessment_id"] for a in assessments]))
            if len(history) > 1:
                st.plotly_chart(charts.score_trend(history), width="stretch")
            st.dataframe(pd.DataFrame([{
                "Mock #": a["attempt_number"], "Date": a["assessment_date"], "Final score": final_label(a),
                "HR /100": a["total_score"], "ML/DL": quiz_label(a),
                "Category": category_label(a["readiness_category"]),
                "Trainer": (a.get("trainers") or {}).get("full_name", ""),
            } for a in assessments]), hide_index=True, width="stretch")
            st.button("Open in Assessment History", on_click=navigate("Assessment History", ah_student_id=student_id))

            st.markdown("**Feedback reports (PDF)**")
            reports = {r["assessment_id"]: r for r in list_reports()}
            for a in assessments:
                status = (reports.get(a["assessment_id"]) or {}).get("status")
                c1, c2, c3 = st.columns([3, 1.4, 1.6])
                c1.write(f"Mock {a['attempt_number']} · {a['assessment_date']} · final {final_label(a)} "
                         f"({category_label(a['readiness_category'])})")
                c2.markdown(status_badge(status) if status else status_badge("pending", "No report"),
                            unsafe_allow_html=True)
                with c3:
                    if status is None:
                        st.button("Create report", key=f"mk_{a['assessment_id']}",
                                  on_click=navigate("Feedback Reports", fr_assessment_id=a["assessment_id"]))
                    else:
                        pdf_download_button(a["assessment_id"], status, key="profile")
        actions = list_actions(student_id)
        if actions:
            st.markdown("**Improvement actions**")
            st.dataframe(pd.DataFrame([{
                "Action": x["action_description"], "Priority": x["priority"].title(),
                "Due": x.get("due_date") or "—", "Status": ACTION_STATUS_LABELS[x["completion_status"]],
            } for x in actions]), hide_index=True, width="stretch")

    with tab_resume:
        _resumes(student)

    with tab_edit:
        data = student_form(f"edit_student_{student_id}", existing=student)
        if data:
            try:
                update_student(student_id, data, keep_consent_date=student.get("consent_date"))
                flash("Student details updated.")
                st.rerun()
            except DatabaseError as exc:
                st.error(exc.user_message)

    with tab_delete:
        st.write("Deleting a student permanently removes their profile, resume files, resume reviews, "
                 "assessments, feedback reports and improvement actions. Use this for data-deletion requests.")
        if confirm_destructive(f"del_student_{student_id}", "Delete this student…",
                               "This cannot be undone. All records for this student will be deleted.",
                               confirm_text=student["student_code"]):
            try:
                delete_student(student_id)
                st.session_state.pop("selected_student_id", None)
                flash(f"Deleted {student['full_name']} and all related records.")
                st.rerun()
            except DatabaseError as exc:
                st.error(exc.user_message)


def _resumes(student: dict) -> None:
    settings = get_settings()
    upload = st.file_uploader(
        f"Upload a resume (PDF or DOCX, max {settings.max_upload_mb} MB)", type=["pdf", "docx"],
        key=f"upload_{student['student_id']}",
    )
    if upload is not None and st.button("Upload and extract text", type="primary"):
        try:
            with st.spinner("Uploading and reading the resume…"):
                record, extraction = upload_resume(student["student_id"], upload.name, upload.getvalue(),
                                                   current_trainer().trainer_id)
            flash(f"Uploaded {record['file_name']} ({extraction.word_count} words extracted).")
            for warning in extraction.warnings:
                flash(warning, "warning")
            st.rerun()
        except ResumeFileError as exc:
            st.error(str(exc))
        except DatabaseError as exc:
            st.error(exc.user_message)

    resumes = list_resumes(student["student_id"])
    if not resumes:
        empty_state("No resume uploaded", "Upload the student's latest resume to enable screening.")
        return
    for i, r in enumerate(resumes):
        with st.container(border=True):
            c1, c2, c3 = st.columns([4, 1.3, 1.3])
            latest = " · latest" if i == 0 else ""
            c1.markdown(f"**{r['file_name']}**{latest}")
            c1.caption(f"Uploaded {str(r['uploaded_at'])[:16].replace('T', ' ')} · {r['file_size_bytes'] / 1024:.0f} KB")
            download_key = f"dl_{r['resume_id']}"
            if st.session_state.get(download_key):
                c2.download_button("Save file", st.session_state[download_key], file_name=r["file_name"],
                                   mime=r["mime_type"], key=f"{download_key}_btn")
            elif c2.button("Download", key=f"{download_key}_get"):
                try:
                    st.session_state[download_key] = download_resume(r["storage_path"])
                    st.rerun()
                except DatabaseError as exc:
                    st.error(exc.user_message)
            with c3:
                if confirm_destructive(f"del_resume_{r['resume_id']}", "Delete",
                                       "Delete this resume file and its screening reviews?"):
                    try:
                        delete_resume(r)
                        flash("Resume deleted.")
                        st.rerun()
                    except DatabaseError as exc:
                        st.error(exc.user_message)
