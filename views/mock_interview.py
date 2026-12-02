"""Structured 15-minute HR and behavioural mock interview with a fixed core question set."""

from __future__ import annotations

import uuid
from datetime import date

import pandas as pd
import streamlit as st

from components import charts
from components.interview_form import bound_text_area, criterion_scoring, question_card, quiz_question
from components.ui import (
    category_badge,
    confirm_destructive,
    empty_state,
    flash,
    go_to,
    navigate,
    note,
    page_header,
    show_flash,
    student_label,
)
from src.assessment_service import (
    delete_draft,
    load_draft,
    load_questions,
    save_assessment,
    save_draft,
)
from src.auth import current_trainer
from src.constants import TARGET_ROLES
from src.database import DatabaseError
from src.interview_engine import (
    STAGES,
    TARGET_DURATION_MIN,
    InterviewSession,
    core_questions,
    default_question_bank,
    questions_by_stage,
    stage_for_elapsed,
)
from src.report_service import create_initial_report
from src.scoring import (
    FAIRNESS_REMINDERS,
    FINAL_SCORE_FORMULA,
    RUBRIC,
    ScoreValidationError,
    final_max,
    final_score,
    summarise_scores,
)
from src.technical_bank import QUIZ_SIZE
from src.student_service import get_student, list_resume_reviews, list_students

SESSION_KEY = "interview"
TOKEN_KEY = "interview_token"
# Fixed on purpose: a changing label (e.g. a live counter) resets Streamlit to the first tab on every click.
TAB_LABELS = ["1. Interview notes", "2. ML/DL questions", "3. Scoring", "4. Review and save"]


def _session() -> InterviewSession | None:
    return st.session_state.get(SESSION_KEY)


def _set_session(session: InterviewSession | None) -> None:
    if session is None:
        st.session_state.pop(SESSION_KEY, None)
        st.session_state.pop(TOKEN_KEY, None)
    else:
        st.session_state[SESSION_KEY] = session
        st.session_state[TOKEN_KEY] = uuid.uuid4().hex[:8]  # fresh widget keys for this session


def _question_bank():
    questions = load_questions()
    if not questions:
        st.warning("The question bank in the database is empty — using the built-in standard questions. "
                   "Run supabase/seed.sql to store them.")
        questions = default_question_bank()
    return questions


def render() -> None:
    page_header("HR Mock Interview", "15-minute HR and behavioural interview with the same 8 questions for every student. "
                "You enter every score; the feedback report is drafted for you.")
    show_flash()
    session = _session()
    if session is None:
        _setup()
    else:
        _conduct(session)


# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------


def _setup() -> None:
    trainer = current_trainer()
    students = list_students(limit=5000)
    if not students:
        empty_state("No students yet", "Add a student before starting a mock interview.")
        st.button("Go to Students", on_click=navigate("Students"))
        return
    ids = [s["student_id"] for s in students]
    preselect = st.session_state.get("iv_student_id")
    student_id = st.selectbox(
        "Student", ids, index=ids.index(preselect) if preselect in ids else None, placeholder="Choose a student",
        format_func=lambda sid: student_label(next(s for s in students if s["student_id"] == sid)),
    )
    if not student_id:
        return
    st.session_state["iv_student_id"] = student_id
    student = get_student(student_id)

    draft = load_draft(student_id, trainer.trainer_id)
    if draft:
        st.info("You have an unfinished interview for this student.")
        c1, c2 = st.columns(2)
        if c1.button("Resume unfinished interview", type="primary"):
            _set_session(draft)
            st.rerun()
        if c2.button("Discard it and start again"):
            delete_draft(student_id, trainer.trainer_id)
            flash("Unfinished interview discarded.")
            st.rerun()
        return

    questions = core_questions(_question_bank())

    with st.form("interview_setup"):
        c1, c2 = st.columns(2)
        role = c1.selectbox("Target role for this interview", TARGET_ROLES,
                            index=TARGET_ROLES.index(student["target_role"]) if student["target_role"] in TARGET_ROLES else 0)
        interview_date = c2.date_input("Assessment date", value=date.today(), max_value=date.today())
        reviews = [r for r in list_resume_reviews(student_id) if r["status"] == "approved"]
        review_id = st.selectbox(
            "Link an approved resume review (recommended)", [None] + [r["review_id"] for r in reviews],
            format_func=lambda rid: "No resume review" if rid is None else next(
                f"Approved {str(r['approved_at'])[:10]} · {r['target_role']}" for r in reviews if r["review_id"] == rid),
            index=1 if reviews else 0,
        )
        st.markdown("**The 8 questions** (the same for every student, so results are comparable):")
        by_stage = questions_by_stage(questions)
        lines = []
        for stage in STAGES:
            for q in by_stage[stage.key]:
                lines.append(f"{len(lines) + 1}. {q.text}  \n<span style='color:#6B7280;font-size:.85rem'>"
                             f"{stage.title} · {stage.start_min}–{stage.end_min} min</span>")
        st.markdown("\n".join(lines), unsafe_allow_html=True)
        ask_quiz = st.checkbox(f"Also ask the {QUIZ_SIZE} ML/DL questions (1 mark each, added to the HR score → "
                               f"final out of {100 + QUIZ_SIZE})", value=True,
                               help="Untick for a student whose role does not need ML/DL questions; "
                                    "their final score is then the HR score out of 100.")
        start = st.form_submit_button("Start interview", type="primary")
    if not reviews:
        st.caption("No approved resume review for this student yet — you can still run the interview.")
    if start:
        session = InterviewSession(student_id=student_id, student_name=student["full_name"], target_role=role,
                                   resume_review_id=review_id, assessment_date=interview_date.isoformat(),
                                   selected_question_keys=[q.key for q in questions], quiz_enabled=ask_quiz)
        session.ensure_quiz()
        _set_session(session)
        st.rerun()


# ---------------------------------------------------------------------------
# Conducting the interview
# ---------------------------------------------------------------------------


def _conduct(session: InterviewSession) -> None:
    trainer = current_trainer()
    token = st.session_state.get(TOKEN_KEY) or "x"
    questions = _session_questions(session)

    top_l, top_r = st.columns([3, 2])
    top_l.markdown(f"#### {session.student_name}")
    top_l.caption(f"Target role: {session.target_role} · Date: {session.assessment_date}")
    with top_r:
        b1, b2 = st.columns(2)
        if b1.button("💾 Save draft", width="stretch"):
            try:
                save_draft(session, trainer.trainer_id)
                st.toast("Draft saved")
            except DatabaseError as exc:
                st.error(exc.user_message)
        with b2:
            if confirm_destructive("cancel_interview", "Cancel interview", "Discard this interview and its notes?"):
                try:
                    delete_draft(session.student_id, trainer.trainer_id)
                except DatabaseError:
                    pass
                _set_session(None)
                flash("Interview cancelled.", "info")
                st.rerun()

    session.ensure_quiz()  # older drafts are moved onto the fixed 15 questions
    # Tab labels must never change between reruns: Streamlit treats a renamed tab set as new and jumps back to
    # the first tab (that made every ticked answer jump to "Interview notes"). Progress is shown inside the tab.
    tab_interview, tab_quiz, tab_score, tab_review = st.tabs(TAB_LABELS)
    with tab_interview:
        _timer(session)
        _notes(session, questions, token)
    with tab_quiz:
        _quiz(session, token)
    with tab_score:
        _scoring(session, token)
    with tab_review:
        _review_and_save(session)


def _quiz(session: InterviewSession, token: str) -> None:
    enabled_key = f"iv_{token}_quiz_enabled"
    st.toggle(f"Ask the {QUIZ_SIZE} ML/DL questions in this interview", value=session.quiz_enabled, key=enabled_key,
              on_change=lambda: setattr(session, "quiz_enabled", bool(st.session_state[enabled_key])))
    if not session.quiz_enabled:
        st.info("ML/DL questions are switched off for this interview. The final score will be the HR score out of 100.")
        return
    answered = QUIZ_SIZE - len(session.quiz_unanswered())
    st.progress(answered / QUIZ_SIZE, text=f"Ticked {answered} of {QUIZ_SIZE}")
    note(f"Read each question and its four options aloud, then tick the option the student chooses. "
         f"Marking is automatic: 1 mark per correct answer, added to the HR score (final out of {100 + QUIZ_SIZE}).")
    for number, item in enumerate(session.quiz_items(), start=1):
        quiz_question(session, number, item, token)
    missing = session.quiz_unanswered()
    if missing:
        st.caption(f"Not yet ticked: {', '.join(map(str, missing))}")
    else:
        st.success("All ML/DL answers ticked. They will be marked automatically when you save.")


def _session_questions(session: InterviewSession) -> dict:
    """Bank questions, plus any question in an older saved draft rebuilt from its notes."""
    from src.interview_engine import Question

    questions = {q.key: q for q in _question_bank()}
    for key in session.selected_question_keys:
        if key not in questions and key in session.answers:
            a = session.answers[key]
            q = Question(a.question_id, a.category, a.text, "", None, True, True, a.display_order)
            questions[key] = q
    return questions


@st.fragment(run_every=15)
def _timer(session: InterviewSession) -> None:
    if not session.started_at:
        c1, c2 = st.columns([1, 3])
        if c1.button("▶ Start timer", type="primary"):
            session.start_timer()
            st.rerun()
        c2.caption("Start the timer when the interview begins. Stage guidance follows the 15-minute plan.")
        return
    elapsed = session.elapsed_minutes()
    stage = stage_for_elapsed(elapsed)
    over = elapsed > TARGET_DURATION_MIN
    c1, c2 = st.columns([1, 3])
    c1.metric("Elapsed", f"{int(elapsed)} min {int((elapsed % 1) * 60):02d} s")
    with c2:
        st.progress(min(1.0, elapsed / TARGET_DURATION_MIN),
                    text=(f"⏰ Over {TARGET_DURATION_MIN} minutes — move to closing." if over
                          else f"Now: {stage.title} ({stage.start_min}–{stage.end_min} min)"))
        st.caption(stage.tip)


def _notes(session: InterviewSession, questions: dict, token: str) -> None:
    note("Record what you observe: specific words, examples and behaviour. Avoid judgements about personality, "
         "accent or nervousness. Notes are saved to the draft when you click 'Save draft'.")
    selected = [questions[k] for k in session.selected_question_keys if k in questions]
    by_stage = questions_by_stage(selected)
    current = stage_for_elapsed(session.elapsed_minutes()).key if session.started_at else "introduction"
    for stage in STAGES:
        st.markdown(f"##### {stage.title} · {stage.start_min}–{stage.end_min} min")
        if not by_stage[stage.key]:
            st.caption("No questions in this stage.")
        for q in by_stage[stage.key]:
            question_card(session, q, token, expanded=(stage.key == current and not session.notes_for(q).has_content()))

    st.markdown("##### Overall notes")
    bound_text_area("Overall interview notes (shown to the student as trainer comments after your review)",
                    session, "overall_notes", f"iv_{token}_overall", height=110, max_chars=5000)


def _scoring(session: InterviewSession, token: str) -> None:
    with st.expander("Fairness reminders", expanded=True):
        for reminder in FAIRNESS_REMINDERS:
            st.markdown(f"- {reminder}")
    st.caption("For each criterion: enter a whole-number score and tick what you observed. "
               "The total, category and the report's evidence are filled in automatically.")
    for criterion in RUBRIC:
        criterion_scoring(session, criterion, token)
    entered = [s.score for s in session.scores.values() if s.score is not None]
    st.info(f"Scored {len(entered)} of {len(RUBRIC)} criteria · running total {sum(entered)} / 100")


def _review_and_save(session: InterviewSession) -> None:
    if not session.scoring_complete():
        missing = [c.name for c in RUBRIC if session.scores[c.key].score is None]
        st.warning("Score every criterion before saving. Missing: " + ", ".join(missing))
        return
    try:
        summary = summarise_scores(session.score_values())
    except ScoreValidationError as exc:
        st.error(str(exc))
        return

    quiz = session.quiz_result()
    quiz_missing = session.quiz_unanswered()
    quiz_correct = quiz.correct if session.quiz_enabled else None
    quiz_total = quiz.total if session.quiz_enabled else None
    final = final_score(summary.total, quiz_correct, quiz_total)
    out_of = final_max(quiz_total)
    category = summary.category  # from the HR score out of 100
    c1, c2 = st.columns([1, 2])
    with c1:
        st.plotly_chart(charts.score_gauge(summary.total, category.code), width="stretch")
        st.caption("Gauge: HR score out of 100 (decides the category)")
    with c2:
        st.markdown(category_badge(category.code), unsafe_allow_html=True)
        st.write(f"**Final score {final} / {out_of}** — Category {category.code}: {category.interpretation}")
        lines = f"- HR interview: **{summary.total} / 100** (decides the category)"
        if session.quiz_enabled:
            lines += (f"\n- ML/DL questions: **{quiz.correct} / {quiz.total}** correct"
                      + (f" — {len(quiz_missing)} not ticked yet" if quiz_missing else ""))
        st.markdown(lines)
        st.caption(f"{FINAL_SCORE_FORMULA}. The category is a training indicator, not a guarantee of employment.")
    st.dataframe(pd.DataFrame([{
        "Criterion": c.name, "Score": f"{summary.criterion_scores[c.key]} / {c.max_score}",
        "Evidence": session.scores[c.key].evidence_text() or "—",
        "Note": session.scores[c.key].observation or "—",
    } for c in RUBRIC]), hide_index=True, width="stretch")

    answered = session.answered()
    st.caption(f"{len(answered)} question(s) have notes recorded.")
    missing_evidence = session.missing_evidence()
    if missing_evidence:
        st.warning("Tick at least one observation on the Scoring tab for: " + ", ".join(missing_evidence)
                   + ". This becomes the evidence in the student's report, so nothing needs adding later.")
    if session.duration_minutes is None:
        session.duration_minutes = max(1, round(session.elapsed_minutes())) if session.started_at else TARGET_DURATION_MIN
    duration_key = f"iv_{st.session_state.get(TOKEN_KEY)}_duration"
    st.number_input("Interview duration (minutes)", min_value=1, max_value=180, value=int(session.duration_minutes),
                    key=duration_key,
                    on_change=lambda: setattr(session, "duration_minutes", int(st.session_state[duration_key])))
    confirmed = st.checkbox("I confirm these scores are my own judgement, based on the evidence recorded. "
                            "Saved assessments cannot be edited.")
    st.caption("When you save, the feedback report is drafted automatically from your scores and notes.")
    if quiz_missing:
        st.warning(f"Tick the student's answer for ML/DL question(s) {', '.join(map(str, quiz_missing))} on the "
                   "ML/DL questions tab (use 'No answer / don't know' if they did not answer).")
    if st.button("Save assessment", type="primary",
                 disabled=not confirmed or bool(missing_evidence) or bool(quiz_missing)):
        try:
            with st.spinner("Saving…"):
                assessment_id = save_assessment(session)
        except (ScoreValidationError, ValueError) as exc:
            st.error(str(exc))
            return
        except DatabaseError as exc:
            st.error(exc.user_message)
            return
        _set_session(None)
        st.session_state["fr_assessment_id"] = assessment_id
        flash(f"Assessment saved: final score {final}/{out_of} (HR {summary.total}/100"
              + (f" + ML/DL {quiz.correct}/{quiz.total}" if session.quiz_enabled else "") + f") — Category {category.code}.")
        try:
            with st.spinner("Drafting the feedback report from your notes…"):
                create_initial_report(assessment_id, current_trainer().trainer_id)
            flash("The feedback report has been drafted from your notes. Review it below and approve it.", "info")
        except DatabaseError as exc:
            flash(f"The assessment is saved, but the report draft could not be created ({exc.user_message}). "
                  "Use 'Create the report' on this page.", "warning")
        go_to("Feedback Reports")
