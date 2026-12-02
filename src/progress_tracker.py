"""Progress tracking across mock interviews (pure functions, no I/O).

Input is a student's assessment history: assessment rows plus their
``assessment_evidence`` rows. Historical records are never modified; every
comparison is computed on the fly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from src.scoring import RUBRIC, RUBRIC_BY_KEY, WEAKNESS_THRESHOLD


@dataclass
class AttemptRecord:
    assessment_id: str
    attempt_number: int
    assessment_date: str
    total_score: int
    readiness_category: str
    criterion_scores: dict[str, int]

    def pct(self, key: str) -> float | None:
        score = self.criterion_scores.get(key)
        return None if score is None else score / RUBRIC_BY_KEY[key].max_score

    @property
    def label(self) -> str:
        return f"Mock {self.attempt_number}"


def build_history(assessments: list[dict[str, Any]], evidence_rows: list[dict[str, Any]]) -> list[AttemptRecord]:
    """Combine assessment rows and evidence rows into ordered attempt records."""
    by_assessment: dict[str, dict[str, int]] = {}
    for row in evidence_rows:
        by_assessment.setdefault(row["assessment_id"], {})[row["criterion_key"]] = int(row["score"])
    records = [
        AttemptRecord(
            assessment_id=a["assessment_id"],
            attempt_number=int(a.get("attempt_number") or 0),
            assessment_date=str(a.get("assessment_date")),
            total_score=int(a["total_score"]),
            readiness_category=a["readiness_category"],
            criterion_scores=by_assessment.get(a["assessment_id"], {}),
        )
        for a in assessments
    ]
    return sorted(records, key=lambda r: (r.attempt_number, r.assessment_date))


def score_progression(history: list[AttemptRecord]) -> pd.DataFrame:
    """One row per attempt with total, change from previous and from first."""
    rows = []
    first = history[0].total_score if history else 0
    previous = None
    for record in history:
        rows.append({
            "Attempt": record.label,
            "Date": record.assessment_date,
            "Total": record.total_score,
            "Category": record.readiness_category,
            "Change vs previous": None if previous is None else record.total_score - previous,
            "Change vs first": record.total_score - first,
        })
        previous = record.total_score
    return pd.DataFrame(rows)


def criterion_matrix(history: list[AttemptRecord], as_percent: bool = True) -> pd.DataFrame:
    """Criterion × attempt table (percent of maximum by default)."""
    data = {}
    for record in history:
        column = {}
        for c in RUBRIC:
            value = record.criterion_scores.get(c.key)
            if value is not None and as_percent:
                value = round(100 * value / c.max_score, 1)
            column[c.name] = value
        data[record.label] = column
    return pd.DataFrame(data)


def criterion_change(history: list[AttemptRecord]) -> pd.DataFrame:
    """First vs latest score per criterion."""
    if not history:
        return pd.DataFrame(columns=["Criterion", "First", "Latest", "Maximum", "Change"])
    first, latest = history[0], history[-1]
    rows = []
    for c in RUBRIC:
        start, end = first.criterion_scores.get(c.key), latest.criterion_scores.get(c.key)
        rows.append({"Criterion": c.name, "First": start, "Latest": end, "Maximum": c.max_score,
                     "Change": None if start is None or end is None else end - start})
    return pd.DataFrame(rows)


@dataclass
class WeaknessAnalysis:
    repeated: list[str] = field(default_factory=list)   # weak now AND weak before
    resolved: list[str] = field(default_factory=list)   # weak before, not weak now
    new: list[str] = field(default_factory=list)        # weak now, never weak before
    consistent_strengths: list[str] = field(default_factory=list)  # ≥80% in every attempt


def weakness_analysis(history: list[AttemptRecord], threshold: float = WEAKNESS_THRESHOLD) -> WeaknessAnalysis:
    """Classify criteria using the weakness threshold (default: below 60% of maximum)."""
    result = WeaknessAnalysis()
    if not history:
        return result
    latest, earlier = history[-1], history[:-1]
    for c in RUBRIC:
        now = latest.pct(c.key)
        if now is None:
            continue
        weak_now = now < threshold
        weak_before = any(p is not None and p < threshold for p in (r.pct(c.key) for r in earlier))
        if weak_now and weak_before:
            result.repeated.append(c.name)
        elif weak_now:
            result.new.append(c.name)
        elif weak_before:
            result.resolved.append(c.name)
        pcts = [r.pct(c.key) for r in history if r.pct(c.key) is not None]
        if pcts and all(p >= 0.8 for p in pcts):
            result.consistent_strengths.append(c.name)
    return result


def recurring_improvement_areas(history: list[AttemptRecord], threshold: float = WEAKNESS_THRESHOLD) -> list[tuple[str, int]]:
    """Criteria that were weak in more than one attempt, with the count, most frequent first."""
    counts = []
    for c in RUBRIC:
        n = sum(1 for r in history if r.pct(c.key) is not None and r.pct(c.key) < threshold)
        if n > 1:
            counts.append((c.name, n))
    return sorted(counts, key=lambda x: -x[1])


def improvement_summary(history: list[AttemptRecord]) -> dict[str, Any]:
    if not history:
        return {"attempts": 0}
    first, latest = history[0], history[-1]
    best = max(history, key=lambda r: r.total_score)
    return {
        "attempts": len(history),
        "first_score": first.total_score,
        "latest_score": latest.total_score,
        "best_score": best.total_score,
        "change": latest.total_score - first.total_score,
        "first_category": first.readiness_category,
        "latest_category": latest.readiness_category,
    }


def action_summary(actions: list[dict[str, Any]]) -> dict[str, int]:
    summary = {"pending": 0, "in_progress": 0, "completed": 0}
    for a in actions:
        status = a.get("completion_status", "pending")
        summary[status] = summary.get(status, 0) + 1
    summary["open"] = summary["pending"] + summary["in_progress"]
    return summary
