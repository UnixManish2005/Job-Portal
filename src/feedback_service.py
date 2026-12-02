"""Feedback report and improvement-action data access."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from src.constants import ACTION_STATUSES, PRIORITIES
from src.database import DatabaseError, execute, get_client
from src.feedback_generator import FeedbackContent, PlanItem, fairness_check, content_to_text
from src.validators import clean_text, optional_text


# ---------------------------------------------------------------------------
# Feedback reports
# ---------------------------------------------------------------------------


def get_report(assessment_id: str) -> dict[str, Any] | None:
    rows = execute(
        "load the feedback report",
        get_client().table("feedback_reports").select("*, approver:trainers!feedback_reports_approved_by_fkey(full_name)")
        .eq("assessment_id", assessment_id).limit(1),
    )
    return rows[0] if rows else None


def list_reports() -> list[dict[str, Any]]:
    return execute(
        "load feedback reports",
        get_client().table("feedback_reports").select("report_id, assessment_id, status, source, approved_at, updated_at"),
    )


def save_report(
    assessment_id: str, content: FeedbackContent, source: str, ai_model: str | None, trainer_id: str
) -> dict[str, Any]:
    """Create or update the report as a DRAFT (any edit returns it to draft)."""
    record = {
        "assessment_id": assessment_id,
        "content": content.model_dump(),
        "source": source,
        "ai_model": ai_model,
        "status": "draft",
        "approved_by": None,
        "approved_at": None,
        "created_by": trainer_id,
    }
    rows = execute(
        "save the feedback report",
        get_client().table("feedback_reports").upsert(record, on_conflict="assessment_id"),
    )
    if not rows:
        raise DatabaseError("The feedback report could not be saved.")
    return rows[0]


def approval_blockers(content: FeedbackContent) -> list[str]:
    """Problems that must be fixed before a report can be approved."""
    from src.feedback_generator import MISSING_EVIDENCE, VERIFY_PREFIX

    blockers = []
    for item in [*content.strengths, *content.development_areas, *content.behavioural_observations, *content.resume_observations]:
        if item.evidence.strip() == MISSING_EVIDENCE:
            blockers.append(f"Add evidence for: {item.point[:70]}")
        elif item.evidence.startswith(VERIFY_PREFIX):
            blockers.append(f"Verify or edit the evidence for: {item.point[:70]} (remove '{VERIFY_PREFIX.strip()}' once checked)")
    if not content.summary.strip():
        blockers.append("Add an assessment summary.")
    if not content.reassessment_recommendation.strip():
        blockers.append("Add a reassessment recommendation.")
    return blockers


def approve_report(assessment_id: str, content: FeedbackContent, trainer_id: str, acknowledged_fairness: bool) -> dict[str, Any]:
    blockers = approval_blockers(content)
    if blockers:
        raise DatabaseError("The report cannot be approved yet: " + " ".join(blockers[:3]))
    if fairness_check(content_to_text(content)) and not acknowledged_fairness:
        raise DatabaseError("Review the fairness warnings and confirm before approving.")
    rows = execute(
        "approve the feedback report",
        get_client().table("feedback_reports").update({
            "content": content.model_dump(),
            "status": "approved",
            "approved_by": trainer_id,
            "approved_at": datetime.now(timezone.utc).isoformat(),
        }).eq("assessment_id", assessment_id),
    )
    if not rows:
        raise DatabaseError("Save the report as a draft before approving it.")
    return rows[0]


def reopen_report(assessment_id: str) -> None:
    execute(
        "reopen the report",
        get_client().table("feedback_reports").update({"status": "draft", "approved_by": None, "approved_at": None})
        .eq("assessment_id", assessment_id),
    )


# ---------------------------------------------------------------------------
# Improvement actions
# ---------------------------------------------------------------------------


def list_actions(student_id: str) -> list[dict[str, Any]]:
    return execute(
        "load improvement actions",
        get_client().table("improvement_actions").select("*").eq("student_id", student_id)
        .order("completion_status").order("due_date"),
    )


def actions_for_assessment(assessment_id: str) -> list[dict[str, Any]]:
    return execute(
        "load improvement actions",
        get_client().table("improvement_actions").select("action_id, criterion_key, action_description")
        .eq("assessment_id", assessment_id),
    )


def create_action(
    *, student_id: str, assessment_id: str | None, description: str, priority: str,
    due_date: date | None, criterion_key: str | None, trainer_id: str,
) -> dict[str, Any]:
    description = clean_text(description, 1000)
    if len(description) < 5:
        raise DatabaseError("Describe the action in at least 5 characters.")
    if priority not in PRIORITIES:
        raise DatabaseError("Choose a valid priority.")
    rows = execute(
        "add the improvement action",
        get_client().table("improvement_actions").insert({
            "student_id": student_id,
            "assessment_id": assessment_id,
            "criterion_key": criterion_key,
            "action_description": description,
            "priority": priority,
            "due_date": due_date.isoformat() if due_date else None,
            "created_by": trainer_id,
        }),
    )
    return rows[0]


def create_actions_from_plan(student_id: str, assessment_id: str, plan: list[PlanItem], trainer_id: str,
                             due: date | None) -> int:
    existing = {a["action_description"].strip().lower() for a in actions_for_assessment(assessment_id)}
    created = 0
    for item in plan:
        if item.action.strip().lower() in existing:
            continue
        create_action(student_id=student_id, assessment_id=assessment_id, description=item.action,
                      priority=item.priority, due_date=due, criterion_key=item.criterion_key, trainer_id=trainer_id)
        created += 1
    return created


def update_action_status(action_id: str, status: str, evidence: str | None) -> None:
    if status not in ACTION_STATUSES:
        raise DatabaseError("Choose a valid status.")
    record = {
        "completion_status": status,
        "completion_evidence": optional_text(evidence, 2000),
        "completed_at": datetime.now(timezone.utc).isoformat() if status == "completed" else None,
    }
    execute("update the improvement action",
            get_client().table("improvement_actions").update(record).eq("action_id", action_id))


def delete_action(action_id: str) -> None:
    execute("delete the improvement action",
            get_client().table("improvement_actions").delete().eq("action_id", action_id))
