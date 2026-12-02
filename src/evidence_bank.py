"""Ready-made, observable evidence statements for each rubric criterion.

Trainers tick what they saw instead of typing it, which makes evidence
quicker to record and worded the same way by every trainer. Statements
describe observable behaviour only — never personality, accent, appearance or
background — so they pass the fairness checks.

Ticked statements are stored in ``assessment_evidence.candidate_evidence`` as
plain text (no database change), and split back into "observed" and "to
improve" when the feedback report is drafted.
"""

from __future__ import annotations

EVIDENCE_OPTIONS: dict[str, dict[str, tuple[str, ...]]] = {
    "resume_quality": {
        "positive": (
            "Explained own contribution to each project discussed",
            "Resume details matched answers consistently",
            "Described project outcomes or results",
            "Resume is clearly structured and relevant to the role",
        ),
        "improve": (
            "Could not explain own contribution to a listed project",
            "Needed prompting to explain resume items",
            "Project descriptions lacked outcomes or results",
            "Some resume details were unclear or inconsistent",
        ),
    },
    "self_introduction": {
        "positive": (
            "Introduction had a clear structure (present, past, future)",
            "Linked background to the target role",
            "Introduction was a suitable length (about 1–2 minutes)",
            "Mentioned relevant projects or skills",
        ),
        "improve": (
            "Introduction mostly repeated the resume",
            "No clear link to the target role",
            "Introduction was too short or too long",
            "Introduction lacked a clear structure",
        ),
    },
    "communication": {
        "positive": (
            "Answered the question asked directly",
            "Gave structured answers supported by examples",
            "Asked for clarification when unsure",
            "Answered concisely without repeated prompting",
        ),
        "improve": (
            "Needed repeated follow-up prompts",
            "Answers drifted away from the question",
            "Main point of answers was unclear",
            "Answers were very brief and lacked examples",
        ),
    },
    "behavioural": {
        "positive": (
            "Gave specific, real examples",
            "Clearly described own actions ('I did…')",
            "Shared the result or lesson learned",
            "Discussed a conflict or mistake constructively",
        ),
        "improve": (
            "Examples were generic or hypothetical",
            "Used 'we' without explaining own role",
            "Did not mention the result or lesson learned",
            "Could not recall a relevant example",
        ),
    },
    "situational": {
        "positive": (
            "Would inform the manager or team early",
            "Prioritised tasks sensibly",
            "Handled disagreement respectfully with reasons",
            "Recognised the ethical or confidentiality responsibility",
        ),
        "improve": (
            "Did not mention informing the manager or stakeholders",
            "Proposed approach was passive or unclear",
            "Would act alone without consulting others",
            "Missed the ethical or confidentiality aspect",
        ),
    },
    "professionalism": {
        "positive": (
            "Used respectful, professional language throughout",
            "Spoke about own work with confidence",
            "Handled an unknown question honestly",
            "Stayed composed when asked follow-up questions",
        ),
        "improve": (
            "Understated own contributions",
            "Found it hard to continue when asked follow-up questions",
            "Used informal language in places",
            "Guessed instead of saying they were unsure",
        ),
    },
    "career_clarity": {
        "positive": (
            "Gave specific reasons for choosing the role",
            "Described preparation already done for the role",
            "Stated realistic short-term goals",
            "Showed understanding of what the entry-level role involves",
        ),
        "improve": (
            "Reasons for choosing the role were generic",
            "Could not describe preparation steps",
            "Goals were vague or unrealistic",
            "Showed limited understanding of the role",
        ),
    },
    "etiquette": {
        "positive": (
            "Joined on time and ready",
            "Greeted and closed politely",
            "Listened attentively without interrupting",
            "Asked a thoughtful question at the end",
        ),
        "improve": (
            "Started late or was not ready",
            "Interrupted the interviewer",
            "Did not ask any question at the close",
            "Seemed distracted during the interview",
        ),
    },
}


def options_for(criterion_key: str) -> list[str]:
    """All statements for a criterion: what went well first, then what to improve."""
    entry = EVIDENCE_OPTIONS.get(criterion_key, {})
    return [*entry.get("positive", ()), *entry.get("improve", ())]


def is_positive(criterion_key: str, statement: str) -> bool:
    return statement in EVIDENCE_OPTIONS.get(criterion_key, {}).get("positive", ())


def compose_evidence(tags: list[str], note: str = "") -> str:
    """Store ticked statements and an optional free-text note as one evidence string."""
    parts = [t.strip().rstrip(".") for t in tags if t and t.strip()]
    text = "; ".join(parts)
    note = (note or "").strip()
    if note:
        text = f"{text}. {note}" if text else note
    return text


def split_evidence(criterion_key: str, text: str) -> tuple[list[str], list[str], str]:
    """Split a stored evidence string into (observed strengths, to improve, other text)."""
    if not text:
        return [], [], ""
    entry = EVIDENCE_OPTIONS.get(criterion_key, {})
    positive, improve = [], []
    remaining = text
    for statement in entry.get("positive", ()):
        if statement in remaining:
            positive.append(statement)
            remaining = remaining.replace(statement, "")
    for statement in entry.get("improve", ()):
        if statement in remaining:
            improve.append(statement)
            remaining = remaining.replace(statement, "")
    other = remaining.lstrip(" ;.\n").rstrip(" ;\n")  # keep the trainer's own punctuation
    return positive, improve, other
