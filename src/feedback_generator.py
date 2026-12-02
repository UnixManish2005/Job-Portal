"""Evidence-based feedback generation (template + optional AI assistance).

Principles
* Feedback is built ONLY from what the trainer recorded: rubric scores,
  observations, evidence, per-question notes and the approved resume review.
* Every strength and development area carries the evidence it is based on.
  Missing evidence is flagged for the trainer instead of being invented.
* Scores never appear in the editable content: reports read scores from the
  database, so neither the trainer's text edits nor AI can change them.
* AI output is a DRAFT. It is checked for (a) evidence that cannot be traced to
  the trainer's notes and (b) language about protected characteristics,
  honesty, personality or employability, and those items are flagged.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.ai_client import AIClient, redact_pii
from src.scoring import (
    CATEGORY_BY_CODE,
    RUBRIC,
    RUBRIC_BY_KEY,
    WEAKNESS_THRESHOLD,
    ReadinessCategory,
    band_for_score,
    readiness_category,
)

MISSING_EVIDENCE = "[Trainer to add evidence before approving]"
VERIFY_PREFIX = "[VERIFY] "

# Which rubric criterion each interview stage mainly informs.
CATEGORY_TO_CRITERION = {
    "introduction": "self_introduction",
    "resume": "resume_quality",
    "behavioural": "behavioural",
    "situational": "situational",
    "hr": "career_clarity",
    "closing": "etiquette",
}

# Practice library: concrete, student-friendly actions per criterion.
PRACTICE_LIBRARY: dict[str, dict[str, Any]] = {
    "resume_quality": {
        "action": "Rewrite each project as: problem → what you personally did → tools → result. Start every bullet with an action verb.",
        "activities": [
            "Explain each resume project aloud in under 90 seconds, covering your own contribution and the result.",
            "Ask a peer to point at any line of your resume; practise explaining it with a specific detail.",
        ],
    },
    "self_introduction": {
        "action": "Prepare a 60–90 second introduction: present (who you are), past (relevant projects/education), future (why this role).",
        "activities": [
            "Record your introduction three times and check it fits within 90 seconds.",
            "End your introduction with one sentence linking your background to the target role.",
        ],
    },
    "communication": {
        "action": "Answer with the main point first, then one specific example, then stop. Ask for clarification if a question is unclear.",
        "activities": [
            "Practise the 'Point – Example – Link' structure on five common HR questions.",
            "Pause for two seconds before answering to organise your thoughts.",
        ],
    },
    "behavioural": {
        "action": "Prepare four STAR stories (teamwork, mistake, feedback, initiative) that state what YOU did and the result.",
        "activities": [
            "Write each STAR story in four short lines, then practise telling it in under two minutes.",
            "Replace 'we did' with 'I did' when describing your own actions in team examples.",
        ],
    },
    "situational": {
        "action": "For scenario questions, explain: understand the situation → communicate early → options → action → follow-up.",
        "activities": [
            "Practise three workplace scenarios (deadline risk, conflicting priorities, disagreement) using that structure.",
            "For each scenario, name who you would inform and when.",
        ],
    },
    "professionalism": {
        "action": "Speak about your own work with confidence: describe what you did and what you learned without understating it.",
        "activities": [
            "Practise answering 'I am not sure, but here is how I would find out' for questions you cannot answer.",
            "Do a mock interview with a peer who asks challenging follow-up questions.",
        ],
    },
    "career_clarity": {
        "action": "Research the target role and write three specific reasons you want it, plus a realistic three-year goal.",
        "activities": [
            "Read three entry-level job descriptions for the role and list the common expectations.",
            "Practise 'Why this role?' and 'Where do you see yourself in three years?' with specific examples.",
        ],
    },
    "etiquette": {
        "action": "Prepare two thoughtful questions for the interviewer and plan a polite opening and closing.",
        "activities": [
            "Prepare questions about the team, learning opportunities or the first three months in the role.",
            "Join online interviews five minutes early and test your audio and camera beforehand.",
        ],
    },
}


# ---------------------------------------------------------------------------
# Content models (stored as JSON in feedback_reports.content)
# ---------------------------------------------------------------------------


class Observation(BaseModel):
    point: str
    evidence: str = ""


class DevelopmentArea(BaseModel):
    point: str
    evidence: str = ""
    recommended_action: str = ""


class PlanItem(BaseModel):
    action: str
    priority: Literal["high", "medium", "low"] = "medium"
    timeframe: str = "Before the next mock interview"
    criterion_key: str | None = None


class FeedbackContent(BaseModel):
    summary: str = ""
    resume_observations: list[Observation] = Field(default_factory=list)
    behavioural_observations: list[Observation] = Field(default_factory=list)
    communication_assessment: str = ""
    strengths: list[Observation] = Field(default_factory=list)
    development_areas: list[DevelopmentArea] = Field(default_factory=list)
    practice_activities: list[str] = Field(default_factory=list)
    improvement_plan: list[PlanItem] = Field(default_factory=list)
    reassessment_recommendation: str = ""
    trainer_comments: str = ""


# ---------------------------------------------------------------------------
# Context assembled from the database records
# ---------------------------------------------------------------------------


@dataclass
class CriterionResult:
    key: str
    name: str
    score: int
    max_score: int
    observation: str
    candidate_evidence: str

    @property
    def pct(self) -> float:
        return self.score / self.max_score if self.max_score else 0.0

    @property
    def band(self) -> str:
        return band_for_score(self.score, self.max_score)


@dataclass
class FeedbackContext:
    target_role: str
    total_score: int
    category: ReadinessCategory
    criteria: list[CriterionResult]
    answers: list[dict[str, Any]]
    overall_notes: str = ""
    resume_review: dict[str, Any] = field(default_factory=dict)
    candidate_name: str = ""
    quiz_responses: list[dict[str, Any]] = field(default_factory=list)
    final_score: int | None = None

    @property
    def quiz_total(self) -> int:
        return len(self.quiz_responses)

    @property
    def quiz_correct(self) -> int:
        return sum(1 for r in self.quiz_responses if r.get("is_correct"))

    @property
    def final(self) -> int:
        return int(self.final_score) if self.final_score is not None else self.total_score + self.quiz_correct

    @property
    def final_max(self) -> int:
        return 100 + self.quiz_total

    def answers_for(self, criterion_key: str) -> list[dict[str, Any]]:
        return [a for a in self.answers if CATEGORY_TO_CRITERION.get(a.get("question_category")) == criterion_key]


def build_context(
    assessment: dict[str, Any],
    evidence_rows: list[dict[str, Any]],
    answer_rows: list[dict[str, Any]],
    resume_review: dict[str, Any] | None = None,
    candidate_name: str = "",
) -> FeedbackContext:
    by_key = {row["criterion_key"]: row for row in evidence_rows}
    criteria = []
    for c in RUBRIC:
        row = by_key.get(c.key)
        if row is None:
            continue
        criteria.append(CriterionResult(
            key=c.key, name=c.name, score=int(row["score"]), max_score=int(row.get("maximum_score") or c.max_score),
            observation=(row.get("observation") or "").strip(),
            candidate_evidence=(row.get("candidate_evidence") or "").strip(),
        ))
    total = int(assessment["total_score"])
    quiz = list(assessment.get("quiz_responses") or [])
    final = assessment.get("final_score")
    if final is None:  # e.g. built before saving, or an older row
        from src.scoring import final_score as compute_final

        final = compute_final(total, sum(1 for r in quiz if r.get("is_correct")) if quiz else None, len(quiz) or None)
    category = CATEGORY_BY_CODE.get(assessment.get("readiness_category") or "") or readiness_category(total)
    final_review = (resume_review or {}).get("final_review") or {}
    return FeedbackContext(
        target_role=assessment.get("target_role", ""),
        total_score=total,
        category=category,
        criteria=criteria,
        answers=sorted(answer_rows, key=lambda a: a.get("display_order") or 0),
        overall_notes=(assessment.get("overall_notes") or "").strip(),
        resume_review=final_review if (resume_review or {}).get("status") == "approved" else {},
        candidate_name=candidate_name,
        quiz_responses=quiz,
        final_score=int(final),
    )


# ---------------------------------------------------------------------------
# Deterministic template generator (no AI)
# ---------------------------------------------------------------------------


def _join(*parts: str) -> str:
    return " ".join(p.strip().rstrip(".") + "." for p in parts if p and p.strip())


def _point_and_evidence(ctx: FeedbackContext, crit: CriterionResult, positive: bool) -> tuple[str, str]:
    """Return (point, evidence) for a criterion without repeating the same text twice.

    Priority for evidence: ticked statements of the matching kind ("went well" for
    strengths, "to improve" for development areas) → other recorded evidence →
    matching per-question notes → ticked statements of the other kind → the
    trainer's own note. When the note is used as evidence, the point falls back
    to the rubric band descriptor.
    """
    from src.evidence_bank import split_evidence

    descriptor = RUBRIC_BY_KEY[crit.key].band_descriptors[crit.band]
    went_well, to_improve, other = split_evidence(crit.key, crit.candidate_evidence)
    field_name = "positive_observations" if positive else "improvement_observations"
    notes = [f"{a['question_text']} — {a.get(field_name)}" for a in ctx.answers_for(crit.key) if a.get(field_name)]
    matching, opposite = (went_well, to_improve) if positive else (to_improve, went_well)
    evidence = "; ".join(matching) or other or "; ".join(notes[:2]) or "; ".join(opposite)
    if evidence:
        return f"{crit.name}: {crit.observation or descriptor}", evidence
    if crit.observation:
        return f"{crit.name}: {descriptor}", crit.observation
    return f"{crit.name}: {descriptor}", MISSING_EVIDENCE


def generate_template_feedback(ctx: FeedbackContext) -> tuple[FeedbackContent, list[str]]:
    """Build a complete, evidence-linked draft from trainer records only."""
    warnings: list[str] = []
    ranked = sorted(ctx.criteria, key=lambda c: c.pct, reverse=True)
    strong = [c for c in ranked if c.pct >= 0.8][:4]
    weak = sorted([c for c in ctx.criteria if c.pct < 0.7], key=lambda c: c.pct)[:4]
    if not weak and ctx.criteria and ctx.category.code != "A":
        weak = [min(ctx.criteria, key=lambda c: c.pct)]
    strong = [c for c in strong if c not in weak]  # a criterion is never both a strength and a focus area

    strengths = []
    for c in strong:
        point, evidence = _point_and_evidence(ctx, c, positive=True)
        if evidence == MISSING_EVIDENCE:
            warnings.append(f"No evidence recorded for strength '{c.name}'.")
        strengths.append(Observation(point=point, evidence=evidence))

    development, plan, activities = [], [], []
    for c in weak:
        lib = PRACTICE_LIBRARY[c.key]
        point, evidence = _point_and_evidence(ctx, c, positive=False)
        if evidence == MISSING_EVIDENCE:
            warnings.append(f"No evidence recorded for development area '{c.name}'.")
        development.append(DevelopmentArea(point=point, evidence=evidence, recommended_action=lib["action"]))
        plan.append(PlanItem(
            action=lib["action"],
            priority="high" if c.pct < WEAKNESS_THRESHOLD else "medium",
            timeframe="Within the next week" if c.pct < WEAKNESS_THRESHOLD else "Before the next mock interview",
            criterion_key=c.key,
        ))
        activities.extend(lib["activities"])

    # ML/DL questions: a strength at 80%+, a development area below 60% (evidence = the recorded answers).
    if ctx.quiz_total:
        from src.technical_quiz import topic_rows, topic_scores_from_responses

        rows = topic_rows(topic_scores_from_responses(ctx.quiz_responses))
        by_topic = "; ".join(f"{r['topic']} {r['correct']}/{r['total']}" for r in rows)
        point = f"ML/DL concepts: answered {ctx.quiz_correct} of {ctx.quiz_total} questions correctly"
        pct = ctx.quiz_correct / ctx.quiz_total
        if pct >= 0.8:
            strengths.append(Observation(point=point, evidence=f"Correct by topic: {by_topic}"))
        elif pct < WEAKNESS_THRESHOLD:
            missed = [r.get("question", "") for r in ctx.quiz_responses if not r.get("is_correct")]
            weak_rows = [r for r in rows if r["weak"]] or rows[:1]
            action = " ".join(r["practice"] for r in weak_rows)
            development.append(DevelopmentArea(
                point=point, evidence=f"Correct by topic: {by_topic}. Missed, for example: " + "; ".join(missed[:3]),
                recommended_action=action))
            plan.append(PlanItem(action=action, priority="high" if pct < 0.4 else "medium",
                                 timeframe="Within the next two weeks"))
            activities.extend(r["practice"] for r in weak_rows)

    # Behavioural / situational observations from per-question notes.
    behavioural = []
    for a in ctx.answers:
        if a.get("question_category") not in {"behavioural", "situational", "hr"}:
            continue
        evidence = (a.get("candidate_response_notes") or "").strip()
        star = a.get("star_elements") or []
        if star:
            missing = [s for s in ("situation", "task", "action", "result") if s not in star]
            evidence = _join(evidence, "STAR elements shown: " + ", ".join(star)
                             + (f"; not shown: {', '.join(missing)}" if missing else ""))
        for key in ("positive_observations", "improvement_observations"):
            if a.get(key):
                behavioural.append(Observation(point=f"{a['question_text']} — {a[key].strip()}",
                                               evidence=evidence or MISSING_EVIDENCE))

    # Resume observations: approved resume review + rubric notes.
    resume_obs = []
    rv = ctx.resume_review
    for s in (rv.get("strengths") or [])[:3]:
        resume_obs.append(Observation(point=s, evidence="Approved resume review"))
    for g in (rv.get("gaps") or [])[:4]:
        resume_obs.append(Observation(point=g, evidence="Approved resume review"))
    resume_crit = next((c for c in ctx.criteria if c.key == "resume_quality"), None)
    if resume_crit and (resume_crit.observation or resume_crit.candidate_evidence):
        resume_obs.append(Observation(point=resume_crit.observation or "Resume discussion during interview",
                                      evidence=resume_crit.candidate_evidence or resume_crit.observation))
    if not resume_obs:
        warnings.append("No approved resume review or resume observations are linked to this assessment.")

    comm = next((c for c in ctx.criteria if c.key == "communication"), None)
    if comm:
        communication = _join(
            f"{RUBRIC_BY_KEY['communication'].band_descriptors[comm.band]}",
            f"Observation: {comm.observation}" if comm.observation else "",
            f"Evidence: {comm.candidate_evidence}" if comm.candidate_evidence else "",
        )
        if not (comm.observation or comm.candidate_evidence):
            warnings.append("No communication observation or evidence recorded.")
    else:
        communication = ""

    strong_names = ", ".join(c.name.lower() for c in strong[:2]) or "—"
    weak_names = ", ".join(c.name.lower() for c in weak[:2]) or "maintaining current performance"
    quiz_text = (f" plus {ctx.quiz_correct} of {ctx.quiz_total} ML/DL questions answered correctly" if ctx.quiz_total
                 else "")
    summary = (
        f"In this mock interview for the {ctx.target_role} role, the final score was {ctx.final}/{ctx.final_max}: "
        f"an HR interview score of {ctx.total_score}/100 (Category {ctx.category.code}: {ctx.category.label})"
        f"{quiz_text}. "
        f"Strongest areas: {strong_names}. Main focus for improvement: {weak_names}. "
        "This is a training indicator, not a prediction of hiring outcomes."
    )

    content = FeedbackContent(
        summary=summary,
        resume_observations=resume_obs,
        behavioural_observations=behavioural[:8],
        communication_assessment=communication,
        strengths=strengths,
        development_areas=development,
        practice_activities=list(dict.fromkeys(activities))[:8],
        improvement_plan=plan,
        reassessment_recommendation=ctx.category.reassessment,
        trainer_comments=ctx.overall_notes,
    )
    warnings.extend(fairness_check(content_to_text(content)))
    return content, list(dict.fromkeys(warnings))


# ---------------------------------------------------------------------------
# Safety checks applied to every draft (template, AI or trainer-edited)
# ---------------------------------------------------------------------------

FAIRNESS_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\baccent\b", "Mentions accent — accent must not be assessed."),
    (r"\b(?:caste|religio\w*|hindu|muslim|christian|sikh|jain|buddhist)\b", "Mentions caste or religion."),
    (r"\b(?:gender|female|male|woman|women|girl|boy)\b", "Mentions gender."),
    (r"\b(?:disab\w*|handicap\w*)\b", "Mentions disability."),
    (r"\b(?:too (?:young|old)|\bage\b|aged)\b", "Mentions age."),
    (r"\b(?:appearance|good[- ]looking|attractive|dress(?:ed)? poorly|skin colou?r|complexion|overweight|fat)\b",
     "Mentions appearance."),
    (r"\b(?:poor family|rural background|village background|economic background|socio-?economic)\b",
     "Mentions socioeconomic background."),
    (r"\b(?:dishonest\w*|liar|lying|lied|untrustworthy|fake)\b", "Questions honesty — hesitation is not dishonesty."),
    (r"\b(?:lazy|stupid|dumb|unintelligent|not (?:very )?(?:smart|intelligent)|slow learner)\b",
     "Judges intelligence or character."),
    (r"\b(?:introvert\w*|extrovert\w*|personality)\b", "Comments on personality."),
    (r"\b(?:unemployable|not employable|will not get (?:a )?job|won'?t get (?:a )?job|guarantee\w*|definitely (?:get|be) (?:hired|placed))\b",
     "Makes a claim about employability or guaranteed outcomes."),
    (r"\bnervous\w*\b", "Mentions nervousness — make sure it is not treated as a lack of competence."),
)


def fairness_check(text: str) -> list[str]:
    """Return warnings for language the trainer must review before approval."""
    warnings = []
    for pattern, message in FAIRNESS_PATTERNS:
        match = re.search(pattern, text, re.I)
        if match:
            warnings.append(f"Fairness check: {message} (found '{match.group(0)}')")
    return warnings


def content_to_text(content: FeedbackContent) -> str:
    return json.dumps(content.model_dump(), ensure_ascii=False)


def _source_corpus(ctx: FeedbackContext) -> str:
    parts = [ctx.overall_notes]
    for c in ctx.criteria:
        parts += [c.observation, c.candidate_evidence]
    for a in ctx.answers:
        parts += [str(a.get(k) or "") for k in (
            "question_text", "candidate_response_notes", "positive_observations",
            "improvement_observations", "follow_up_questions", "trainer_comments")]
    for r in ctx.quiz_responses:
        parts += [str(r.get("question") or ""), str(r.get("correct_option") or "")]
    for v in ctx.resume_review.values():
        parts += v if isinstance(v, list) else [str(v)]
    return " ".join(p for p in parts if p)


def evidence_supported(evidence: str, corpus: str, threshold: float = 0.6) -> bool:
    """True if most meaningful words of the evidence appear in the trainer's notes."""
    if not evidence or evidence == MISSING_EVIDENCE:
        return True  # already flagged as missing
    words = [w for w in re.findall(r"[a-z0-9]+", evidence.lower()) if len(w) >= 4]
    if not words:
        return True
    corpus_words = set(re.findall(r"[a-z0-9]+", corpus.lower()))
    return sum(w in corpus_words for w in words) / len(words) >= threshold


def verify_content_evidence(content: FeedbackContent, ctx: FeedbackContext) -> tuple[FeedbackContent, list[str]]:
    """Flag AI-written evidence that cannot be traced to the trainer's records."""
    corpus = _source_corpus(ctx)
    warnings = []

    def check(items):
        for item in items:
            if not item.evidence.strip():
                item.evidence = MISSING_EVIDENCE
            elif not evidence_supported(item.evidence, corpus) and not item.evidence.startswith(VERIFY_PREFIX):
                warnings.append(f"Evidence not found in trainer notes: '{item.evidence[:80]}'")
                item.evidence = VERIFY_PREFIX + item.evidence

    check(content.strengths)
    check(content.development_areas)
    check(content.behavioural_observations)
    check(content.resume_observations)
    return content, warnings


# ---------------------------------------------------------------------------
# AI-assisted drafting
# ---------------------------------------------------------------------------

FEEDBACK_TASK = """
Convert the trainer's records of an HR and behavioural mock interview into professional, specific,
constructive feedback for the student, for the {role} role.

Rules:
- Use ONLY the trainer records provided. Every strength, development area and observation must include
  'evidence' that paraphrases or quotes a specific trainer note. If no evidence exists, write
  "{missing}" as the evidence.
- Avoid generic statements. Weak: "Communication needs improvement." Better: "The candidate needed repeated
  prompts to explain their project contribution and did not give a specific teamwork example. Practise
  structured answers using the STAR approach."
- Do NOT include or change any scores, totals or categories; do not mention numbers of points.
- Address the student in a supportive, professional tone they can understand.
- recommended_action and improvement_plan must be concrete and practicable within two weeks.
- practice_activities: 4–8 specific activities linked to the development areas.
- reassessment_recommendation: use the category guidance provided.
- trainer_comments: leave as the trainer's overall notes, lightly polished for clarity, without new claims.
""".strip()


def _ai_payload(ctx: FeedbackContext) -> str:
    names = [ctx.candidate_name] if ctx.candidate_name else None
    data = {
        "target_role": ctx.target_role,
        "readiness_category": f"{ctx.category.code} — {ctx.category.label}",
        "category_guidance": ctx.category.reassessment,
        "criteria": [
            {
                "criterion": c.name,
                "performance_band": c.band,
                "trainer_observation": redact_pii(c.observation, names),
                "candidate_evidence": redact_pii(c.candidate_evidence, names),
            }
            for c in ctx.criteria
        ],
        "question_notes": [
            {k: redact_pii(str(a.get(k) or ""), names) for k in (
                "question_category", "question_text", "candidate_response_notes", "positive_observations",
                "improvement_observations", "follow_up_questions", "trainer_comments")}
            | {"star_elements_shown": a.get("star_elements") or []}
            for a in ctx.answers
        ],
        "approved_resume_review": {k: v for k, v in ctx.resume_review.items() if k != "trainer_notes"},
        "trainer_overall_notes": redact_pii(ctx.overall_notes, names),
        "ml_dl_quiz": {"correct": ctx.quiz_correct, "total": ctx.quiz_total,
                       "missed_questions": [r.get("question") for r in ctx.quiz_responses if not r.get("is_correct")]},
        "practice_library": {c.name: PRACTICE_LIBRARY[c.key] for c in ctx.criteria if c.pct < 0.8},
    }
    return json.dumps(data, ensure_ascii=False)


def generate_ai_feedback(client: AIClient, ctx: FeedbackContext) -> tuple[FeedbackContent, list[str]]:
    """AI-polished draft. Returns (content, warnings). Raises AIUnavailableError on failure."""
    content = client.generate(
        task=FEEDBACK_TASK.format(role=ctx.target_role, missing=MISSING_EVIDENCE),
        payload=_ai_payload(ctx),
        output_model=FeedbackContent,
        max_output_tokens=4000,
    )
    content.reassessment_recommendation = content.reassessment_recommendation or ctx.category.reassessment
    content, warnings = verify_content_evidence(content, ctx)
    warnings += [f"No evidence for: {i.point[:60]}" for i in content.strengths + content.development_areas
                 if i.evidence == MISSING_EVIDENCE]
    warnings += fairness_check(content_to_text(content))
    return content, list(dict.fromkeys(warnings))


# ---------------------------------------------------------------------------
# AI coaching tools (Module 8) with deterministic fallbacks
# ---------------------------------------------------------------------------


class SampleQuestion(BaseModel):
    question: str
    what_good_looks_like: str


class SampleQuestionSet(BaseModel):
    questions: list[SampleQuestion] = Field(default_factory=list)


class StarStructure(BaseModel):
    situation: str = ""
    task: str = ""
    action: str = ""
    result: str = ""
    gaps_to_fill: list[str] = Field(default_factory=list)
    coaching_tips: list[str] = Field(default_factory=list)


def ai_sample_questions(client: AIClient, role: str, focus_areas: list[str], count: int = 6) -> SampleQuestionSet:
    task = (
        f"Write {count} HR / behavioural practice interview questions for an entry-level {role} candidate, "
        f"focusing on: {', '.join(focus_areas) or 'general HR readiness'}. No technical questions. "
        "For each, describe briefly what a good answer includes."
    )
    result = client.generate(task=task, payload=json.dumps({"role": role, "focus": focus_areas}),
                             output_model=SampleQuestionSet, max_output_tokens=1500)
    result.questions = result.questions[:count]
    return result


def ai_star_structure(client: AIClient, question: str, student_notes: str) -> StarStructure:
    task = (
        "Organise the student's own story notes into a STAR answer outline for the question. Use ONLY facts in "
        "the notes; where a STAR element is missing, leave it empty and add a prompt to gaps_to_fill instead of "
        "inventing details. Add 2–3 coaching tips."
    )
    return client.generate(task=task, payload=json.dumps({"question": question, "notes": redact_pii(student_notes)}),
                           output_model=StarStructure, max_output_tokens=1200)


def template_star_structure(question: str) -> StarStructure:
    return StarStructure(
        situation="Briefly set the scene: where, when and who was involved (1–2 sentences).",
        task="State your responsibility or the goal you had to achieve.",
        action="Describe the specific steps YOU took, using 'I'. This should be the longest part.",
        result="Share the outcome — ideally measurable — and what you learned.",
        gaps_to_fill=[f"Choose a real example that answers: {question}"],
        coaching_tips=[
            "Keep the whole answer to about two minutes.",
            "Pick a recent example from a project, internship or college activity.",
            "End with what you would do the same or differently next time.",
        ],
    )


def template_sample_questions(focus_keys: list[str]) -> SampleQuestionSet:
    from src.question_bank import STANDARD_QUESTIONS

    keys = focus_keys or [c.key for c in RUBRIC]
    chosen = [q for q in STANDARD_QUESTIONS if q.criterion_key in keys] or list(STANDARD_QUESTIONS)
    return SampleQuestionSet(questions=[SampleQuestion(question=q.text, what_good_looks_like=q.guidance) for q in chosen[:8]])
