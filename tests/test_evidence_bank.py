"""Ready-made evidence statements and how they flow into reports."""

from __future__ import annotations

from src.evidence_bank import EVIDENCE_OPTIONS, compose_evidence, is_positive, options_for, split_evidence
from src.feedback_generator import build_context, fairness_check, generate_template_feedback
from src.interview_engine import InterviewSession, build_assessment_payload
from src.scoring import RUBRIC, readiness_category


def test_every_criterion_has_both_kinds_of_statement():
    assert set(EVIDENCE_OPTIONS) == {c.key for c in RUBRIC}
    for key, entry in EVIDENCE_OPTIONS.items():
        assert len(entry["positive"]) >= 3 and len(entry["improve"]) >= 3
        assert options_for(key)[0] in entry["positive"]


def test_statements_are_fair_and_unambiguous():
    statements = [s for entry in EVIDENCE_OPTIONS.values() for group in entry.values() for s in group]
    assert len(statements) == len(set(statements))
    assert not [s for s in statements if fairness_check(s)]
    assert not [(a, b) for a in statements for b in statements if a != b and a in b]


def test_compose_and_split_round_trip():
    key = "communication"
    good, bad = EVIDENCE_OPTIONS[key]["positive"][0], EVIDENCE_OPTIONS[key]["improve"][0]
    text = compose_evidence([good, bad], "Said they would check with the team lead.")
    went_well, to_improve, other = split_evidence(key, text)
    assert went_well == [good] and to_improve == [bad]
    assert other == "Said they would check with the team lead."
    assert is_positive(key, good) and not is_positive(key, bad)
    assert compose_evidence([], "") == ""


def test_ticks_are_saved_as_evidence():
    session = InterviewSession(student_id="s", student_name="S", target_role="Data Analyst")
    for c in RUBRIC:
        session.scores[c.key].score = 1
    session.scores["communication"].evidence_tags = ["Needed repeated follow-up prompts"]
    assert "Communication and listening" not in session.missing_evidence()
    assert "Interview etiquette" in session.missing_evidence()
    payload = build_assessment_payload(session)
    row = next(s for s in payload["scores"] if s["criterion_key"] == "communication")
    assert row["candidate_evidence"] == "Needed repeated follow-up prompts"
    restored = InterviewSession.from_dict(session.to_dict())
    assert restored.scores["communication"].evidence_tags == ["Needed repeated follow-up prompts"]


def test_report_uses_matching_ticks_for_strengths_and_improvements():
    values = [13, 8, 6, 20, 12, 8, 8, 4]  # communication weak (40%); behavioural strongest (100%)
    good = EVIDENCE_OPTIONS["behavioural"]["positive"][0]
    comm_bad = EVIDENCE_OPTIONS["communication"]["improve"][0]
    comm_good = EVIDENCE_OPTIONS["communication"]["positive"][1]
    evidence = {c.key: compose_evidence([EVIDENCE_OPTIONS[c.key]["positive"][0]]) for c in RUBRIC}
    evidence["behavioural"] = compose_evidence([good])
    evidence["communication"] = compose_evidence([comm_good, comm_bad])
    rows = [{"criterion_key": c.key, "score": v, "maximum_score": c.max_score, "observation": "",
             "candidate_evidence": evidence[c.key]} for c, v in zip(RUBRIC, values)]
    total = sum(values)
    ctx = build_context({"total_score": total, "readiness_category": readiness_category(total).code,
                         "target_role": "Data Analyst"}, rows, [])
    content, warnings = generate_template_feedback(ctx)
    strengths = {s.point.split(":")[0]: s.evidence for s in content.strengths}
    development = {d.point.split(":")[0]: d.evidence for d in content.development_areas}
    assert strengths["Behavioural competencies"] == good
    assert development["Communication and listening"] == comm_bad  # the "to improve" tick, not the positive one
    assert not any("No evidence recorded" in w for w in warnings)
