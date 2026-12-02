"""Dashboard metrics (pure functions over student and assessment rows)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.scoring import READINESS_CATEGORIES


@dataclass
class DashboardMetrics:
    total_students: int
    total_assessments: int
    students_assessed: int
    interview_ready: int
    requiring_improvement: int
    nearly_ready: int
    average_score: float | None          # HR score out of 100
    latest_category_counts: dict[str, int]
    all_category_counts: dict[str, int]
    average_quiz: float | None = None    # ML/DL marks (where asked)
    quiz_max: int | None = None


def final_of(assessment: dict[str, Any]) -> int:
    """Final score = HR score + correct ML/DL answers; older rows fall back to the HR score."""
    value = assessment.get("final_score")
    return int(value) if value is not None else int(assessment["total_score"])


def final_max_of(assessment: dict[str, Any]) -> int:
    """Maximum of the final score: 115 with the 15 ML/DL questions, otherwise 100."""
    value = assessment.get("final_max")
    return int(value) if value is not None else 100 + int(assessment.get("quiz_total") or 0)


def final_label(assessment: dict[str, Any]) -> str:
    return f"{final_of(assessment)} / {final_max_of(assessment)}"


def quiz_label(assessment: dict[str, Any]) -> str:
    if assessment.get("quiz_total"):
        return f"{assessment['quiz_correct']}/{assessment['quiz_total']}"
    return "—"


def latest_per_student(assessments: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each student's most recent assessment (highest attempt number, then latest date)."""
    latest: dict[str, dict[str, Any]] = {}
    for a in assessments:
        sid = a["student_id"]
        key = (int(a.get("attempt_number") or 0), str(a.get("assessment_date") or ""), str(a.get("created_at") or ""))
        current = latest.get(sid)
        if current is None or key > (
            int(current.get("attempt_number") or 0), str(current.get("assessment_date") or ""), str(current.get("created_at") or "")
        ):
            latest[sid] = a
    return latest


def compute_dashboard_metrics(students: list[dict[str, Any]], assessments: list[dict[str, Any]]) -> DashboardMetrics:
    """Readiness counts use each student's LATEST assessment so progress is reflected.

    * Interview-ready: latest category A.
    * Requiring improvement: latest category C or D.
    * Nearly ready (B) is shown separately.
    * Average score: mean of each assessed student's latest HR score (out of 100, comparable
      whether or not the ML/DL questions were asked).
    """
    latest = latest_per_student(assessments)
    codes = [c.code for c in READINESS_CATEGORIES]
    latest_counts = {code: 0 for code in codes}
    for a in latest.values():
        latest_counts[a["readiness_category"]] = latest_counts.get(a["readiness_category"], 0) + 1
    all_counts = {code: 0 for code in codes}
    for a in assessments:
        all_counts[a["readiness_category"]] = all_counts.get(a["readiness_category"], 0) + 1
    totals = [int(a["total_score"]) for a in latest.values()]
    with_quiz = [a for a in latest.values() if a.get("quiz_total")]
    return DashboardMetrics(
        total_students=len(students),
        total_assessments=len(assessments),
        students_assessed=len(latest),
        interview_ready=latest_counts["A"],
        requiring_improvement=latest_counts["C"] + latest_counts["D"],
        nearly_ready=latest_counts["B"],
        average_score=round(sum(totals) / len(totals), 1) if totals else None,
        average_quiz=(round(sum(int(a["quiz_correct"]) for a in with_quiz) / len(with_quiz), 1) if with_quiz else None),
        quiz_max=max((int(a["quiz_total"]) for a in with_quiz), default=None),
        latest_category_counts=latest_counts,
        all_category_counts=all_counts,
    )
