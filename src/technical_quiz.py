"""ML/DL quiz asked during the mock interview: build, mark and summarise.

Pure logic (no Streamlit, no database) so it is fully unit-tested.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from src.technical_bank import NO_ANSWER, QUESTIONS_BY_ID, QUIZ_QUESTION_IDS, TOPICS

WEAK_TOPIC_THRESHOLD = 0.6  # below 60% correct in a topic = practise this topic


@dataclass(frozen=True)
class QuizItem:
    qid: str
    topic: str
    text: str
    options: tuple[str, ...]   # in the bank's order, read aloud by the trainer
    correct_option: str


@dataclass
class QuizResult:
    correct: int
    total: int
    topic_scores: dict[str, dict[str, int]]
    responses: list[dict[str, Any]] = field(default_factory=list)

    @property
    def percent(self) -> Decimal:
        return percent(self.correct, self.total)


def percent(correct: int, total: int) -> Decimal:
    """Percentage to one decimal, rounded half-up (matches PostgreSQL round())."""
    if total <= 0:
        return Decimal("0.0")
    return (Decimal(correct) * 100 / Decimal(total)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def _item(qid: str) -> QuizItem:
    q = QUESTIONS_BY_ID[qid]
    return QuizItem(q.qid, q.topic, q.text, tuple(q.options), q.options[q.answer])


def build_quiz(seed: int | None = None) -> list[QuizItem]:
    """The fixed 15 questions, same order for every student. (``seed`` is ignored; kept for old drafts.)"""
    return [_item(qid) for qid in QUIZ_QUESTION_IDS]


def items_from_ids(question_ids: list[str], seed: int | None = None) -> list[QuizItem]:
    """Rebuild the questions for stored ids (unknown ids are skipped)."""
    return [_item(qid) for qid in question_ids if qid in QUESTIONS_BY_ID]


def mark(items: list[QuizItem], answers: dict[str, str | None]) -> QuizResult:
    """Mark ticked answers (question id -> option text). No answer counts as incorrect."""
    topic_scores: dict[str, dict[str, int]] = {}
    responses = []
    correct = 0
    for item in items:
        chosen = answers.get(item.qid)
        if chosen == NO_ANSWER:
            chosen = None
        is_correct = chosen is not None and chosen == item.correct_option
        correct += is_correct
        bucket = topic_scores.setdefault(item.topic, {"correct": 0, "total": 0})
        bucket["total"] += 1
        bucket["correct"] += int(is_correct)
        responses.append({"qid": item.qid, "topic": item.topic, "question": item.text, "chosen": chosen,
                          "correct_option": item.correct_option, "is_correct": is_correct})
    return QuizResult(correct=correct, total=len(items), topic_scores=topic_scores, responses=responses)


def topic_scores_from_responses(responses: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    scores: dict[str, dict[str, int]] = {}
    for r in responses or []:
        bucket = scores.setdefault(r.get("topic", "ml"), {"correct": 0, "total": 0})
        bucket["total"] += 1
        bucket["correct"] += int(bool(r.get("is_correct")))
    return scores


def topic_rows(topic_scores: dict[str, dict[str, int]]) -> list[dict[str, Any]]:
    """Display rows: topic name, correct/total, percent, practice tip if weak."""
    rows = []
    for key, v in topic_scores.items():
        rows.append({
            "key": key, "topic": TOPICS[key].name if key in TOPICS else key,
            "correct": v["correct"], "total": v["total"], "percent": float(percent(v["correct"], v["total"])),
            "weak": v["total"] > 0 and v["correct"] / v["total"] < WEAK_TOPIC_THRESHOLD,
            "practice": TOPICS[key].practice if key in TOPICS else "",
        })
    return sorted(rows, key=lambda r: r["percent"])


def explanation(qid: str) -> str:
    q = QUESTIONS_BY_ID.get(qid)
    return q.explanation if q else ""
