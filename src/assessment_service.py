"""Assessment, question bank and interview-draft data access."""

from __future__ import annotations

from typing import Any

from src.database import DatabaseError, execute, get_client, run
from src.interview_engine import InterviewSession, Question, build_assessment_payload, questions_from_rows

ASSESSMENT_COLUMNS = (
    "assessment_id, student_id, trainer_id, resume_review_id, attempt_number, assessment_date, target_role, "
    "duration_minutes, total_score, quiz_correct, quiz_total, quiz_responses, final_score, final_max, readiness_category, "
    "overall_notes, technical_note, created_at"
)


# ---------------------------------------------------------------------------
# Question bank
# ---------------------------------------------------------------------------


def load_questions(include_inactive: bool = False) -> list[Question]:
    query = get_client().table("interview_questions").select(
        "question_id, category, question_text, guidance, criterion_key, star_applicable, is_custom, is_active, display_order"
    )
    if not include_inactive:
        query = query.eq("is_active", True)
    rows = execute("load the question bank", query)
    return questions_from_rows(rows) if rows else []


# ---------------------------------------------------------------------------
# Assessments
# ---------------------------------------------------------------------------


def save_assessment(session: InterviewSession) -> str:
    """Validate and save through the create_assessment() RPC. Returns the new id."""
    payload = build_assessment_payload(session)  # raises ScoreValidationError / ValueError
    response = run("save the assessment", lambda: get_client().rpc("create_assessment", {"p_payload": payload}).execute())
    assessment_id = response.data
    if isinstance(assessment_id, list):
        assessment_id = assessment_id[0] if assessment_id else None
    if not assessment_id:
        raise DatabaseError("The assessment could not be saved.")
    return str(assessment_id)


def list_assessments(student_id: str | None = None, limit: int = 1000) -> list[dict[str, Any]]:
    query = (
        get_client().table("assessments")
        .select(ASSESSMENT_COLUMNS + ", students(student_code, full_name), trainers(full_name)")
        .order("assessment_date", desc=True).order("created_at", desc=True).limit(limit)
    )
    if student_id:
        query = query.eq("student_id", student_id)
    return execute("load assessments", query)


def get_assessment(assessment_id: str) -> dict[str, Any] | None:
    rows = execute(
        "load the assessment",
        get_client().table("assessments")
        .select(ASSESSMENT_COLUMNS + ", trainers(full_name)")
        .eq("assessment_id", assessment_id).limit(1),
    )
    return rows[0] if rows else None


def get_evidence(assessment_ids: list[str]) -> list[dict[str, Any]]:
    if not assessment_ids:
        return []
    return execute(
        "load assessment evidence",
        get_client().table("assessment_evidence")
        .select("assessment_id, criterion_key, score, maximum_score, observation, candidate_evidence")
        .in_("assessment_id", assessment_ids),
    )


def get_answers(assessment_id: str) -> list[dict[str, Any]]:
    return execute(
        "load interview notes",
        get_client().table("assessment_answers").select("*").eq("assessment_id", assessment_id).order("display_order"),
    )


def get_assessment_bundle(assessment_id: str) -> dict[str, Any]:
    """Assessment with student, evidence, answers and linked resume review."""
    from src.student_service import get_resume_review, get_student

    assessment = get_assessment(assessment_id)
    if assessment is None:
        raise DatabaseError("Assessment not found.")
    review = get_resume_review(assessment["resume_review_id"]) if assessment.get("resume_review_id") else None
    return {
        "assessment": assessment,
        "student": get_student(assessment["student_id"]) or {},
        "evidence": get_evidence([assessment_id]),
        "answers": get_answers(assessment_id),
        "resume_review": review,
    }


def delete_assessment(assessment_id: str) -> bool:
    """Delete an assessment. RLS only allows the trainer who conducted it."""
    rows = execute("delete the assessment",
                   get_client().table("assessments").delete().eq("assessment_id", assessment_id))
    return bool(rows)


# ---------------------------------------------------------------------------
# Interview drafts (private to the trainer)
# ---------------------------------------------------------------------------


def save_draft(session: InterviewSession, trainer_id: str) -> None:
    execute(
        "save the interview draft",
        get_client().table("assessment_drafts").upsert(
            {"trainer_id": trainer_id, "student_id": session.student_id, "payload": session.to_dict()},
            on_conflict="trainer_id,student_id",
        ),
    )


def load_draft(student_id: str, trainer_id: str) -> InterviewSession | None:
    rows = execute(
        "load the interview draft",
        get_client().table("assessment_drafts").select("payload, updated_at")
        .eq("trainer_id", trainer_id).eq("student_id", student_id).limit(1),
    )
    if not rows:
        return None
    try:
        return InterviewSession.from_dict(rows[0]["payload"])
    except (KeyError, TypeError, ValueError):
        return None


def list_drafts(trainer_id: str) -> list[dict[str, Any]]:
    return execute(
        "load interview drafts",
        get_client().table("assessment_drafts").select("student_id, updated_at, students(full_name, student_code)")
        .eq("trainer_id", trainer_id).order("updated_at", desc=True),
    )


def delete_draft(student_id: str, trainer_id: str) -> None:
    execute(
        "discard the interview draft",
        get_client().table("assessment_drafts").delete().eq("trainer_id", trainer_id).eq("student_id", student_id),
    )
