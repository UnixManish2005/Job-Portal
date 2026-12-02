"""Feedback generation: evidence linking, fairness checks, AI verification."""

from __future__ import annotations

import pytest

from src.feedback_generator import (
    MISSING_EVIDENCE,
    VERIFY_PREFIX,
    DevelopmentArea,
    FeedbackContent,
    Observation,
    build_context,
    content_to_text,
    evidence_supported,
    fairness_check,
    generate_ai_feedback,
    generate_template_feedback,
    template_star_structure,
    verify_content_evidence,
)
from src.feedback_service import approval_blockers
from src.scoring import RUBRIC, readiness_category


def make_context(values, observations=True, evidence=None, answers=None, review=None):
    evidence = evidence or {}
    rows = [{
        "criterion_key": c.key, "score": v, "maximum_score": c.max_score,
        "observation": f"Specific observation about {c.name.lower()}." if observations else "",
        "candidate_evidence": evidence.get(c.key, ""),
    } for c, v in zip(RUBRIC, values)]
    total = sum(values)
    assessment = {"total_score": total, "readiness_category": readiness_category(total).code,
                  "target_role": "Data Analyst", "overall_notes": "Keep practising structured answers."}
    return build_context(assessment, rows, answers or [], review, "Aarav Demo")


MIXED = [11, 7, 8, 12, 10, 7, 9, 5]  # 69 -> C


def test_template_feedback_has_all_sections():
    content, _ = generate_template_feedback(make_context(MIXED))
    assert "69/100" in content.summary and "Category C" in content.summary
    assert content.strengths and content.development_areas and content.improvement_plan
    assert content.practice_activities
    assert "3–4 weeks" in content.reassessment_recommendation
    assert content.trainer_comments == "Keep practising structured answers."


def test_development_areas_are_lowest_criteria_with_actions():
    content, _ = generate_template_feedback(make_context(MIXED))
    names = [d.point.split(":")[0] for d in content.development_areas]
    assert "Communication and listening" in names
    assert all(d.recommended_action for d in content.development_areas)
    assert all(p.criterion_key for p in content.improvement_plan)


def test_evidence_preferred_from_candidate_evidence_then_answers():
    answers = [{"question_category": "behavioural", "question_text": "Describe teamwork.",
                "improvement_observations": "Used 'we' throughout.", "display_order": 40}]
    ctx = make_context(MIXED, evidence={"communication": "Needed two prompts to explain own role."}, answers=answers)
    content, _ = generate_template_feedback(ctx)
    by_name = {d.point.split(":")[0]: d for d in content.development_areas}
    assert by_name["Communication and listening"].evidence == "Needed two prompts to explain own role."
    assert "Used 'we' throughout" in by_name["Behavioural competencies"].evidence


def test_missing_evidence_is_flagged_not_invented():
    content, warnings = generate_template_feedback(make_context(MIXED, observations=False))
    assert any(d.evidence == MISSING_EVIDENCE for d in content.development_areas)
    assert any("No evidence recorded" in w for w in warnings)
    assert approval_blockers(content)


def test_point_and_evidence_are_not_duplicated():
    content, _ = generate_template_feedback(make_context(MIXED))
    for item in content.strengths + content.development_areas:
        assert item.point.split(": ", 1)[1] != item.evidence


def test_category_a_has_no_forced_weakness():
    content, _ = generate_template_feedback(make_context([14, 9, 14, 18, 14, 9, 9, 5]))
    assert content.development_areas == []
    assert "Optional reassessment" in content.reassessment_recommendation


def test_only_approved_resume_review_is_used():
    draft = {"status": "draft", "final_review": {"strengths": ["Draft point"]}}
    approved = {"status": "approved", "final_review": {"strengths": ["Approved point"], "gaps": ["Gap point"]}}
    c1, _ = generate_template_feedback(make_context(MIXED, review=draft))
    c2, _ = generate_template_feedback(make_context(MIXED, review=approved))
    assert not any("Draft point" in o.point for o in c1.resume_observations)
    assert any("Approved point" in o.point for o in c2.resume_observations)


def test_star_elements_reported_in_behavioural_observations():
    answers = [{"question_category": "behavioural", "question_text": "Describe a mistake.",
                "candidate_response_notes": "Data entry error found in report.", "positive_observations": "Took ownership.",
                "star_elements": ["situation", "action"], "display_order": 60}]
    content, _ = generate_template_feedback(make_context(MIXED, answers=answers))
    assert "not shown: task, result" in content.behavioural_observations[0].evidence


@pytest.mark.parametrize("text, expected", [
    ("The candidate has a strong accent.", "accent"),
    ("She seemed dishonest when hesitating.", "honesty"),
    ("He is lazy.", "intelligence or character"),
    ("This student is unemployable.", "employability"),
    ("Was nervous at the start.", "nervousness"),
    ("Comes from a poor family background.", "socioeconomic"),
])
def test_fairness_check_flags_inappropriate_language(text, expected):
    warnings = fairness_check(text)
    assert warnings and any(expected in w for w in warnings)


def test_fairness_check_allows_professional_feedback():
    text = ("The candidate required repeated prompts to explain their project contribution and did not give a "
            "specific example when asked about teamwork. Practise structured answers using STAR. "
            "The answer looks well organised.")
    assert fairness_check(text) == []


def test_template_feedback_passes_fairness_check():
    content, _ = generate_template_feedback(make_context(MIXED))
    assert fairness_check(content_to_text(content)) == []


def test_evidence_support_check():
    corpus = "needed two prompts to explain own role in the dashboard project"
    assert evidence_supported("Needed two prompts to explain their role", corpus)
    assert not evidence_supported("Won a national hackathon with a team of ten", corpus)


def test_verify_content_flags_untraceable_ai_evidence():
    ctx = make_context(MIXED, evidence={"communication": "Needed two prompts to explain own role."})
    content = FeedbackContent(
        strengths=[Observation(point="Clear answers", evidence="Needed two prompts to explain own role")],
        development_areas=[DevelopmentArea(point="Leadership", evidence="Led a hackathon team of ten people to victory")],
    )
    checked, warnings = verify_content_evidence(content, ctx)
    assert not checked.strengths[0].evidence.startswith(VERIFY_PREFIX)
    assert checked.development_areas[0].evidence.startswith(VERIFY_PREFIX)
    assert warnings and approval_blockers(checked)


class StubAI:
    """Returns a fixed FeedbackContent, standing in for the OpenAI client."""

    model = "stub"

    def __init__(self, content):
        self.content = content
        self.payloads = []

    def generate(self, *, task, payload, output_model, max_output_tokens=0):
        self.payloads.append(payload)
        return output_model.model_validate(self.content)


def test_ai_feedback_is_checked_and_name_redacted():
    ctx = make_context(MIXED, evidence={"communication": "Aarav needed two prompts to explain own role."})
    stub = StubAI({
        "summary": "Draft summary.",
        "strengths": [{"point": "Calm", "evidence": "invented claim about winning awards abroad"}],
        "development_areas": [{"point": "Structure", "evidence": "needed two prompts to explain own role",
                               "recommended_action": "Practise STAR."}],
        "communication_assessment": "The candidate was nervous.",
    })
    content, warnings = generate_ai_feedback(stub, ctx)
    assert "Aarav" not in stub.payloads[0]
    assert content.strengths[0].evidence.startswith(VERIFY_PREFIX)
    assert any("nervous" in w for w in warnings)
    assert content.reassessment_recommendation  # filled from category if AI omitted it


def test_template_star_structure_has_all_parts():
    star = template_star_structure("Tell me about a challenge you overcame.")
    assert star.situation and star.task and star.action and star.result
