"""Structured 15-minute HR and behavioural mock interview.

Pure session logic lives here (no Streamlit), so it can be unit-tested:
interview stages, the question bank, per-question trainer notes, draft
serialisation and building the payload for ``public.create_assessment``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from src.constants import MAX_NOTE_CHARS, MAX_OVERALL_NOTES_CHARS, TECHNICAL_SEPARATION_NOTE
from src.question_bank import QUESTION_CATEGORIES, STANDARD_QUESTIONS, STAR_ELEMENTS
from src.scoring import RUBRIC, validate_scores
from src.validators import clean_text, optional_text


@dataclass(frozen=True)
class Stage:
    key: str
    title: str
    start_min: int
    end_min: int
    categories: tuple[str, ...]
    tip: str


STAGES: tuple[Stage, ...] = (
    Stage("introduction", "Introduction", 0, 2, ("introduction",),
          "Welcome the student, explain the format, then ask them to introduce themselves."),
    Stage("resume", "Resume walkthrough", 2, 4, ("resume",),
          "Ask about one or two projects and the student's own contribution."),
    Stage("behavioural", "Behavioural questions", 4, 9, ("behavioural",),
          "Probe for a specific real example; STAR is helpful but not mandatory."),
    Stage("situational_hr", "Situational and HR questions", 9, 13, ("situational", "hr"),
          "Look for sensible reasoning and genuine motivation, not 'perfect' answers."),
    Stage("closing", "Candidate questions and closing", 13, 15, ("closing",),
          "Invite questions, thank the student and explain that feedback will follow."),
)
TARGET_DURATION_MIN = 15

NOTE_FIELDS: tuple[tuple[str, str], ...] = (
    ("candidate_response_notes", "Candidate response notes"),
    ("positive_observations", "Positive observations"),
    ("improvement_observations", "Improvement observations"),
    ("follow_up_questions", "Follow-up questions"),
    ("trainer_comments", "Trainer comments"),
)


@dataclass
class Question:
    question_id: str | None
    category: str
    text: str
    guidance: str = ""
    criterion_key: str | None = None
    star_applicable: bool = False
    is_custom: bool = False
    display_order: int = 1000

    @property
    def key(self) -> str:
        """Stable key for UI widgets and note storage."""
        return self.question_id or f"std:{self.category}:{self.display_order}"


def default_question_bank() -> list[Question]:
    """Built-in questions, used if the database bank cannot be loaded."""
    return [
        Question(None, q.category, q.text, q.guidance, q.criterion_key, q.star_applicable, False, q.display_order)
        for q in STANDARD_QUESTIONS
    ]


def core_questions(bank: list[Question]) -> list[Question]:
    """The fixed core set, taken from the bank when present (so database ids are kept),
    otherwise from the built-in questions. Always returned in the standard order."""
    from src.question_bank import CORE_QUESTION_TEXTS

    by_text = {q.text.strip().lower(): q for q in bank}
    defaults = {q.text.strip().lower(): q for q in default_question_bank()}
    return [by_text.get(t.lower()) or defaults[t.lower()] for t in CORE_QUESTION_TEXTS]


def questions_from_rows(rows: list[dict[str, Any]]) -> list[Question]:
    questions = [
        Question(
            question_id=r.get("question_id"),
            category=r["category"],
            text=r["question_text"],
            guidance=r.get("guidance") or "",
            criterion_key=r.get("criterion_key"),
            star_applicable=bool(r.get("star_applicable")),
            is_custom=bool(r.get("is_custom")),
            display_order=int(r.get("display_order") or 1000),
        )
        for r in rows
        if r.get("is_active", True) and r.get("category") in QUESTION_CATEGORIES
    ]
    return sorted(questions, key=lambda q: (list(QUESTION_CATEGORIES).index(q.category), q.display_order, q.text))


def questions_by_stage(questions: list[Question]) -> dict[str, list[Question]]:
    return {stage.key: [q for q in questions if q.category in stage.categories] for stage in STAGES}


def stage_for_elapsed(minutes: float) -> Stage:
    for stage in STAGES:
        if minutes < stage.end_min:
            return stage
    return STAGES[-1]


@dataclass
class AnswerNotes:
    question_key: str
    question_id: str | None
    category: str
    text: str
    display_order: int
    candidate_response_notes: str = ""
    positive_observations: str = ""
    improvement_observations: str = ""
    follow_up_questions: str = ""
    trainer_comments: str = ""
    star_elements: list[str] = field(default_factory=list)

    def has_content(self) -> bool:
        return any(getattr(self, f).strip() for f, _ in NOTE_FIELDS) or bool(self.star_elements)


@dataclass
class CriterionEntry:
    score: int | None = None
    observation: str = ""
    candidate_evidence: str = ""
    evidence_tags: list[str] = field(default_factory=list)  # ticked statements from src/evidence_bank.py

    def has_evidence(self) -> bool:
        return bool(self.evidence_tags or self.observation.strip() or self.candidate_evidence.strip())

    def evidence_text(self) -> str:
        """Ticked statements plus any typed evidence, as stored in the database."""
        from src.evidence_bank import compose_evidence

        return compose_evidence(self.evidence_tags, self.candidate_evidence)


@dataclass
class InterviewSession:
    """Everything the trainer records during one mock interview."""

    student_id: str
    student_name: str
    target_role: str
    resume_review_id: str | None = None
    started_at: str | None = None  # ISO timestamp (UTC)
    assessment_date: str = field(default_factory=lambda: date.today().isoformat())
    selected_question_keys: list[str] = field(default_factory=list)
    answers: dict[str, AnswerNotes] = field(default_factory=dict)
    scores: dict[str, CriterionEntry] = field(default_factory=lambda: {c.key: CriterionEntry() for c in RUBRIC})
    overall_notes: str = ""
    technical_note: str = TECHNICAL_SEPARATION_NOTE
    duration_minutes: int | None = None
    confirmed: bool = False
    # The 15 fixed ML/DL questions (one mark each, added to the HR score -> out of 115).
    quiz_enabled: bool = True     # trainer can switch them off for a non-ML role
    quiz_seed: int | None = None  # unused; kept so older drafts still load
    quiz_qids: list[str] = field(default_factory=list)
    quiz_answers: dict[str, str] = field(default_factory=dict)   # question id -> option ticked

    # -- timing ------------------------------------------------------------
    def start_timer(self, now: datetime | None = None) -> None:
        if not self.started_at:
            self.started_at = (now or datetime.now(timezone.utc)).isoformat()

    def elapsed_minutes(self, now: datetime | None = None) -> float:
        if not self.started_at:
            return 0.0
        start = datetime.fromisoformat(self.started_at)
        return max(0.0, ((now or datetime.now(timezone.utc)) - start).total_seconds() / 60)

    # -- notes -------------------------------------------------------------
    def notes_for(self, question: Question) -> AnswerNotes:
        if question.key not in self.answers:
            self.answers[question.key] = AnswerNotes(
                question.key, question.question_id, question.category, question.text, question.display_order
            )
        return self.answers[question.key]

    def answered(self) -> list[AnswerNotes]:
        return sorted((a for a in self.answers.values() if a.has_content()), key=lambda a: a.display_order)

    # -- scoring -----------------------------------------------------------
    def score_values(self) -> dict[str, int | None]:
        return {k: v.score for k, v in self.scores.items()}

    def scoring_complete(self) -> bool:
        return all(entry.score is not None for entry in self.scores.values())

    def missing_evidence(self) -> list[str]:
        """Criteria with no ticked observation, note or evidence."""
        return [c.name for c in RUBRIC if not self.scores[c.key].has_evidence()]

    # -- ML/DL quiz ---------------------------------------------------------
    def ensure_quiz(self, seed: int | None = None) -> None:
        """Use the fixed 15 ML/DL questions (older drafts are moved onto them; matching answers are kept)."""
        from src.technical_bank import QUIZ_QUESTION_IDS

        if list(self.quiz_qids) != list(QUIZ_QUESTION_IDS):
            self.quiz_qids = list(QUIZ_QUESTION_IDS)
            self.quiz_answers = {q: a for q, a in self.quiz_answers.items() if q in QUIZ_QUESTION_IDS}

    def quiz_items(self):
        from src.technical_quiz import items_from_ids

        return items_from_ids(self.quiz_qids)

    def quiz_unanswered(self) -> list[int]:
        """Question numbers (1-based) with nothing ticked yet (none when the questions are switched off)."""
        if not self.quiz_enabled:
            return []
        return [n for n, qid in enumerate(self.quiz_qids, start=1) if not self.quiz_answers.get(qid)]

    def quiz_result(self):
        from src.technical_quiz import mark

        return mark(self.quiz_items(), self.quiz_answers)

    # -- persistence -------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "InterviewSession":
        session = cls(
            student_id=data["student_id"],
            student_name=data.get("student_name", ""),
            target_role=data.get("target_role", ""),
            resume_review_id=data.get("resume_review_id"),
            started_at=data.get("started_at"),
            assessment_date=data.get("assessment_date") or date.today().isoformat(),
            selected_question_keys=list(data.get("selected_question_keys") or []),
            overall_notes=data.get("overall_notes", ""),
            technical_note=data.get("technical_note") or TECHNICAL_SEPARATION_NOTE,
            duration_minutes=data.get("duration_minutes"),
            quiz_enabled=bool(data.get("quiz_enabled", True)),
            quiz_seed=data.get("quiz_seed"),
            quiz_qids=list(data.get("quiz_qids") or []),
            quiz_answers=dict(data.get("quiz_answers") or {}),
        )
        for key, raw in (data.get("answers") or {}).items():
            allowed = {f for f in AnswerNotes.__dataclass_fields__}
            session.answers[key] = AnswerNotes(**{k: v for k, v in raw.items() if k in allowed})
        for key, raw in (data.get("scores") or {}).items():
            if key in session.scores:
                session.scores[key] = CriterionEntry(
                    score=raw.get("score"), observation=raw.get("observation", ""),
                    candidate_evidence=raw.get("candidate_evidence", ""),
                    evidence_tags=list(raw.get("evidence_tags") or []),
                )
        return session


def build_assessment_payload(session: InterviewSession) -> dict[str, Any]:
    """Validate the session and build the JSON payload for create_assessment().

    The total is NOT included: the database calculates it from the scores.
    Raises ScoreValidationError if any score is missing or out of range.
    """
    validated = validate_scores(session.score_values())
    if session.quiz_enabled and session.quiz_qids and session.quiz_unanswered():
        missing = ", ".join(map(str, session.quiz_unanswered()))
        raise ValueError(f"Tick the student's answer for every ML/DL question (missing: {missing}). "
                         "Use 'No answer / don't know' if they did not answer.")
    try:
        assessment_date = date.fromisoformat(session.assessment_date)
    except ValueError as exc:
        raise ValueError("Assessment date is not valid.") from exc
    if assessment_date > date.today():
        raise ValueError("Assessment date cannot be in the future.")

    duration = session.duration_minutes
    if duration is None and session.started_at:
        duration = max(1, round(session.elapsed_minutes()))
    if duration is not None:
        duration = max(1, min(int(duration), 180))

    scores = [
        {
            "criterion_key": c.key,
            "score": validated[c.key],
            "observation": clean_text(session.scores[c.key].observation, MAX_NOTE_CHARS),
            "candidate_evidence": clean_text(session.scores[c.key].evidence_text(), MAX_NOTE_CHARS),
        }
        for c in RUBRIC
    ]
    answers = []
    for a in session.answered():
        answers.append({
            "question_id": a.question_id,
            "question_category": a.category,
            "question_text": clean_text(a.text, 500),
            "display_order": a.display_order,
            **{f: clean_text(getattr(a, f), MAX_NOTE_CHARS) for f, _ in NOTE_FIELDS},
            "star_elements": [s for s in STAR_ELEMENTS if s in a.star_elements],
        })
    return {
        "student_id": session.student_id,
        "assessment_date": assessment_date.isoformat(),
        "target_role": session.target_role,
        "duration_minutes": duration,
        "resume_review_id": session.resume_review_id,
        "overall_notes": optional_text(session.overall_notes, MAX_OVERALL_NOTES_CHARS),
        "technical_note": optional_text(session.technical_note, 500),
        "scores": scores,
        "answers": answers,
        "quiz_responses": session.quiz_result().responses if (session.quiz_enabled and session.quiz_qids) else [],
    }
