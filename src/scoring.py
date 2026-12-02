"""Recruiter-controlled scoring rubric and readiness calculations.

This module is the single source of truth for the 100-point HR / job-readiness
rubric. ``scripts/generate_seed.py`` writes the same rubric into
``supabase/seed.sql`` so the database can validate scores server-side, and
``tests/test_seed_consistency.py`` guarantees the two never drift apart.

Rules enforced here:
* Every score is entered manually by the trainer (whole points only).
* Each score must lie between 0 and the criterion maximum.
* The total and readiness category are always *calculated*, never typed.
* Technical assessments are never part of this score.
* Nothing in this module calls AI; AI can never change a trainer score.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Mapping

TOTAL_MAX_SCORE = 100

# Band thresholds expressed as a fraction of a criterion's maximum score.
BAND_ORDER = ("strong", "proficient", "developing", "foundational")
BAND_THRESHOLDS = {"strong": 0.85, "proficient": 0.70, "developing": 0.55, "foundational": 0.0}
BAND_LABELS = {
    "strong": "Strong",
    "proficient": "Proficient",
    "developing": "Developing",
    "foundational": "Foundational",
}

# Fraction of the maximum below which a criterion is treated as a weakness in
# progress tracking and feedback generation.
WEAKNESS_THRESHOLD = 0.60


@dataclass(frozen=True)
class Criterion:
    """One rubric criterion with guidance shown to the trainer."""

    key: str
    name: str
    max_score: int
    description: str
    look_for: tuple[str, ...]
    band_descriptors: Mapping[str, str]
    display_order: int

    def band_ranges(self) -> dict[str, tuple[int, int]]:
        """Return inclusive whole-point ranges for each guidance band."""
        return band_ranges(self.max_score)


RUBRIC: tuple[Criterion, ...] = (
    Criterion(
        key="resume_quality",
        name="Resume quality and credibility",
        max_score=15,
        description=(
            "How clearly, accurately and credibly the resume presents the student's "
            "education, projects, experience and skills for the target role. Judge the "
            "document and how well the student can stand behind it — not technical depth."
        ),
        look_for=(
            "Clear structure with standard section headings",
            "Projects explain the problem, the student's own contribution and the outcome",
            "Dates and details are consistent and the student explains them confidently",
            "Content is relevant to the target role; no padding or unexplained claims",
            "Working GitHub / LinkedIn links where relevant",
        ),
        band_descriptors={
            "strong": "Well-structured, role-aligned resume; every claim discussed was explained with specific, consistent detail.",
            "proficient": "Good structure with minor gaps (e.g. one project lacks a clear personal contribution or outcome).",
            "developing": "Several sections unclear or generic; student needed prompting to explain resume items.",
            "foundational": "Key sections missing or inconsistent; student could not explain several listed items.",
        },
        display_order=1,
    ),
    Criterion(
        key="self_introduction",
        name="Self-introduction and personal branding",
        max_score=10,
        description=(
            "Quality of the 'Tell me about yourself' answer: structure, relevance to the "
            "target role, and a clear, memorable summary of who the student is professionally."
        ),
        look_for=(
            "Logical flow (present – past – future, or similar)",
            "Mentions role-relevant education, projects or experience",
            "Appropriate length (about 60–120 seconds)",
            "Ends with why they are interested in this role",
        ),
        band_descriptors={
            "strong": "Concise, well-structured introduction clearly linked to the target role.",
            "proficient": "Clear introduction with minor issues of length, order or relevance.",
            "developing": "Introduction mostly repeats the resume or lacks a clear link to the role.",
            "foundational": "Unstructured or very brief introduction; little professional information shared.",
        },
        display_order=2,
    ),
    Criterion(
        key="communication",
        name="Communication and listening",
        max_score=15,
        description=(
            "Clarity, structure and relevance of answers, and evidence of listening to the "
            "question asked. Do NOT assess accent, fluency of a particular language variety, "
            "or nervousness — assess whether the message was clear and relevant."
        ),
        look_for=(
            "Answers the question that was asked",
            "Organised answers with a clear point and supporting example",
            "Asks for clarification when unsure instead of guessing",
            "Concise — does not need repeated prompting",
        ),
        band_descriptors={
            "strong": "Consistently clear, relevant and well-organised answers; listened carefully and responded directly.",
            "proficient": "Mostly clear and relevant; occasional drifting or need for a follow-up prompt.",
            "developing": "Answers often lacked structure or relevance; several follow-up prompts were needed.",
            "foundational": "Frequently did not address the question or could not convey the main point.",
        },
        display_order=3,
    ),
    Criterion(
        key="behavioural",
        name="Behavioural competencies",
        max_score=20,
        description=(
            "Evidence of teamwork, ownership, learning from mistakes, handling feedback, "
            "initiative and managing deadlines, shown through specific past examples. STAR "
            "structure helps but is not required mechanically."
        ),
        look_for=(
            "Specific real examples rather than hypothetical or generic statements",
            "Clear description of the student's own actions ('I did…')",
            "Reflection on results or lessons learned",
            "Balanced, professional description of conflicts or mistakes",
        ),
        band_descriptors={
            "strong": "Specific, relevant examples for most questions with clear personal actions and results.",
            "proficient": "Relevant examples for most questions; some lacked a clear result or personal role.",
            "developing": "Examples were often generic or hypothetical; personal contribution unclear.",
            "foundational": "Could rarely provide a real example; answers were general statements.",
        },
        display_order=4,
    ),
    Criterion(
        key="situational",
        name="Situational judgement",
        max_score=15,
        description=(
            "Quality of reasoning in workplace scenarios: prioritising, escalating early, "
            "handling disagreement respectfully, responding to criticism, and recognising "
            "ethical or confidentiality issues."
        ),
        look_for=(
            "Considers impact on team, client and deadline",
            "Communicates early with the manager / stakeholders",
            "Respectful, solution-focused approach to disagreement",
            "Recognises ethical and confidentiality obligations",
        ),
        band_descriptors={
            "strong": "Sound, mature reasoning across scenarios with clear, practical next steps.",
            "proficient": "Reasonable approaches; occasionally missed a stakeholder or escalation step.",
            "developing": "Approaches were incomplete or overly passive / overly unilateral.",
            "foundational": "Responses showed limited awareness of workplace expectations.",
        },
        display_order=5,
    ),
    Criterion(
        key="professionalism",
        name="Professionalism and confidence",
        max_score=10,
        description=(
            "Professional conduct, composure and self-assurance when discussing their work. "
            "Initial nervousness is normal and must not be treated as lack of competence; "
            "focus on how the student engages over the whole interview."
        ),
        look_for=(
            "Respectful, professional language throughout",
            "Owns their work and speaks about it with appropriate confidence",
            "Handles unknown questions honestly and calmly",
            "Maintains composure when challenged",
        ),
        band_descriptors={
            "strong": "Consistently professional and composed; spoke about their work with appropriate confidence.",
            "proficient": "Professional throughout with minor moments of hesitation when challenged.",
            "developing": "Professional but often understated their own work or struggled when challenged.",
            "foundational": "Conduct or language was frequently unprofessional for an interview setting.",
        },
        display_order=6,
    ),
    Criterion(
        key="career_clarity",
        name="Career clarity and motivation",
        max_score=10,
        description=(
            "How clearly the student explains why they want the target role, what they "
            "have done to prepare, and realistic short-term career goals."
        ),
        look_for=(
            "Specific reasons for choosing the target role",
            "Preparation steps already taken (projects, courses, practice)",
            "Realistic three-year goals",
            "Understanding of what an entry-level role involves",
        ),
        band_descriptors={
            "strong": "Clear, specific motivation backed by preparation and realistic goals.",
            "proficient": "Motivation is clear; goals or preparation somewhat general.",
            "developing": "Motivation is vague or generic; limited link to preparation.",
            "foundational": "Unable to explain interest in the role or short-term goals.",
        },
        display_order=7,
    ),
    Criterion(
        key="etiquette",
        name="Interview etiquette",
        max_score=5,
        description=(
            "Punctuality, greeting and closing, attentiveness, and asking thoughtful questions "
            "at the end. For online interviews: camera / audio readiness where possible. "
            "Do not assess appearance or personal circumstances."
        ),
        look_for=(
            "On time and ready",
            "Polite greeting and closing",
            "Does not interrupt; attentive throughout",
            "Asks at least one thoughtful question about the role or team",
        ),
        band_descriptors={
            "strong": "Excellent etiquette throughout, including a thoughtful closing question.",
            "proficient": "Good etiquette with one minor lapse (e.g. no closing question).",
            "developing": "Several lapses in etiquette (e.g. interrupting, unprepared start).",
            "foundational": "Etiquette expectations were largely not met.",
        },
        display_order=8,
    ),
)

RUBRIC_BY_KEY: dict[str, Criterion] = {c.key: c for c in RUBRIC}

# Reminders shown on every scoring screen (Section 10 of the requirements).
FAIRNESS_REMINDERS: tuple[str, ...] = (
    "Do not assess accent, caste, religion, gender, disability, age, appearance or socioeconomic background.",
    "Nervousness is not a lack of competence; hesitation is not dishonesty.",
    "An unproven skill is not an absent skill — record what evidence was or was not shown.",
    "Technical skills are assessed separately and are not part of this score.",
    "The readiness category is developmental guidance, not a guarantee of employment.",
)


@dataclass(frozen=True)
class ReadinessCategory:
    code: str
    label: str
    interpretation: str
    min_score: int
    max_score: int
    reassessment: str


READINESS_CATEGORIES: tuple[ReadinessCategory, ...] = (
    ReadinessCategory(
        "A", "Interview Ready", "Interview Ready", 85, 100,
        "Optional reassessment. Continue practising with role-specific mock interviews before real interviews.",
    ),
    ReadinessCategory(
        "B", "Nearly Ready", "Nearly Ready", 70, 84,
        "Reassess in about 2 weeks after working on the listed improvement actions.",
    ),
    ReadinessCategory(
        "C", "Focused Preparation Required", "Focused Preparation Required", 55, 69,
        "Reassess in about 3–4 weeks after completing the improvement plan and guided practice.",
    ),
    ReadinessCategory(
        "D", "Foundational Preparation Required", "Foundational Preparation Required", 0, 54,
        "Reassess in about 4–6 weeks after foundational practice sessions with the trainer.",
    ),
)
CATEGORY_BY_CODE: dict[str, ReadinessCategory] = {c.code: c for c in READINESS_CATEGORIES}

# Final score = HR interview score (out of 100) + ML/DL questions (1 mark each, out of 15).
# Must match the generated columns assessments.final_score / final_max in supabase/schema.sql.
QUIZ_MARKS = 15
FINAL_MAX_WITH_QUIZ = TOTAL_MAX_SCORE + QUIZ_MARKS  # 115
FINAL_SCORE_FORMULA = (f"Final score = HR interview score (out of {TOTAL_MAX_SCORE}) + ML/DL questions "
                       f"(out of {QUIZ_MARKS}) = out of {FINAL_MAX_WITH_QUIZ}")

CATEGORY_DISCLAIMER = (
    "The readiness category (A–D) is based on the HR and behavioural mock interview score out of 100. "
    "It is a training indicator, not a guarantee of employment."
)


class ScoreValidationError(ValueError):
    """Raised when a trainer-entered score is missing or out of bounds."""


@dataclass
class ScoreSummary:
    total: int
    category: ReadinessCategory
    criterion_scores: dict[str, int]
    percentages: dict[str, float] = field(default_factory=dict)


def band_ranges(max_score: int) -> dict[str, tuple[int, int]]:
    """Inclusive whole-point ranges for each band for a given maximum.

    Example for a 15-point criterion: strong 13–15, proficient 11–12,
    developing 9–10, foundational 0–8.
    """
    if max_score <= 0:
        raise ValueError("max_score must be positive")
    lows = {band: math.ceil(round(max_score * BAND_THRESHOLDS[band], 6)) for band in BAND_ORDER}
    lows["foundational"] = 0
    ranges: dict[str, tuple[int, int]] = {}
    upper = max_score
    for band in BAND_ORDER:
        low = min(lows[band], upper)
        ranges[band] = (low, upper)
        upper = low - 1
    return ranges


def band_for_score(score: int, max_score: int) -> str:
    """Return the guidance band key for a score."""
    for band, (low, high) in band_ranges(max_score).items():
        if low <= score <= high:
            return band
    return "foundational"


def validate_score(criterion_key: str, score: object) -> int:
    """Validate one trainer-entered score and return it as an int."""
    criterion = RUBRIC_BY_KEY.get(criterion_key)
    if criterion is None:
        raise ScoreValidationError(f"Unknown rubric criterion: {criterion_key!r}")
    if score is None or isinstance(score, bool):
        raise ScoreValidationError(f"A score is required for '{criterion.name}'.")
    if isinstance(score, float):
        if not score.is_integer():
            raise ScoreValidationError(f"'{criterion.name}' must be a whole number.")
        score = int(score)
    if not isinstance(score, int):
        try:
            score = int(str(score).strip())
        except (TypeError, ValueError) as exc:
            raise ScoreValidationError(f"'{criterion.name}' must be a whole number.") from exc
    if not 0 <= score <= criterion.max_score:
        raise ScoreValidationError(
            f"'{criterion.name}' must be between 0 and {criterion.max_score} (got {score})."
        )
    return score


def validate_scores(scores: Mapping[str, object]) -> dict[str, int]:
    """Validate a complete set of scores. Every criterion must be present."""
    unknown = set(scores) - set(RUBRIC_BY_KEY)
    if unknown:
        raise ScoreValidationError(f"Unknown criteria: {', '.join(sorted(unknown))}")
    missing = [c.name for c in RUBRIC if scores.get(c.key) is None]
    if missing:
        raise ScoreValidationError("Scores are missing for: " + "; ".join(missing))
    return {c.key: validate_score(c.key, scores[c.key]) for c in RUBRIC}


def calculate_total(scores: Mapping[str, object]) -> int:
    """Validate and sum all criterion scores (0–100)."""
    validated = validate_scores(scores)
    total = sum(validated.values())
    if not 0 <= total <= TOTAL_MAX_SCORE:  # defensive; cannot happen if rubric sums to 100
        raise ScoreValidationError("Total score out of range.")
    return total


def readiness_category(total: float) -> ReadinessCategory:
    """Map a total score (0–100) to a readiness category."""
    if isinstance(total, bool) or total is None:
        raise ScoreValidationError("Total score is required.")
    if total < 0 or total > TOTAL_MAX_SCORE:
        raise ScoreValidationError(f"Total score must be between 0 and {TOTAL_MAX_SCORE}.")
    if total >= 85:
        return CATEGORY_BY_CODE["A"]
    if total >= 70:
        return CATEGORY_BY_CODE["B"]
    if total >= 55:
        return CATEGORY_BY_CODE["C"]
    return CATEGORY_BY_CODE["D"]


def summarise_scores(scores: Mapping[str, object]) -> ScoreSummary:
    """Validate scores and return total, category and per-criterion percentages."""
    validated = validate_scores(scores)
    total = sum(validated.values())
    return ScoreSummary(
        total=total,
        category=readiness_category(total),
        criterion_scores=validated,
        percentages={k: v / RUBRIC_BY_KEY[k].max_score for k, v in validated.items()},
    )


def final_score(hr_total: int, quiz_correct: int | None = None, quiz_total: int | None = None) -> int:
    """HR score plus one mark per correct ML/DL answer (e.g. 80 + 12 = 92 out of 115).

    Without ML/DL questions (older assessments, or switched off) it equals the HR score.
    """
    if not 0 <= int(hr_total) <= TOTAL_MAX_SCORE:
        raise ScoreValidationError("HR score must be between 0 and 100.")
    if quiz_total is None or quiz_total == 0:
        return int(hr_total)
    if quiz_correct is None or not 0 <= quiz_correct <= quiz_total:
        raise ScoreValidationError("ML/DL marks must be between 0 and the number of questions.")
    return int(hr_total) + int(quiz_correct)


def final_max(quiz_total: int | None = None) -> int:
    """Maximum final score: 100, or 100 + number of ML/DL questions asked (normally 115)."""
    return TOTAL_MAX_SCORE + (int(quiz_total) if quiz_total else 0)


def final_label(hr_total: int, quiz_correct: int | None = None, quiz_total: int | None = None) -> str:
    return f"{final_score(hr_total, quiz_correct, quiz_total)} / {final_max(quiz_total)}"


def rubric_total() -> int:
    return sum(c.max_score for c in RUBRIC)


assert rubric_total() == TOTAL_MAX_SCORE, "Rubric must total 100 points"
