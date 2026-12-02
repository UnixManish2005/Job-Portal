"""The 15 fixed ML/DL questions: bank quality, marking, final score out of 115 and the PDF section."""

from __future__ import annotations

from decimal import Decimal

import pymupdf
import pytest

from src.scoring import ScoreValidationError, final_label, final_max, final_score, readiness_category
from src.technical_bank import NO_ANSWER, QUESTIONS, QUIZ_QUESTION_IDS, QUIZ_SIZE, TOPICS
from src.technical_quiz import build_quiz, items_from_ids, mark, percent, topic_rows, topic_scores_from_responses


def test_fifteen_fixed_well_formed_questions():
    assert QUIZ_SIZE == 15
    ids = [q.qid for q in QUESTIONS]
    assert ids == list(QUIZ_QUESTION_IDS) and len(set(ids)) == 15
    assert sum(q.topic == "ml" for q in QUESTIONS) == 8 and sum(q.topic == "dl" for q in QUESTIONS) == 7
    for q in QUESTIONS:
        assert q.topic in TOPICS
        assert len(q.options) == 4 and len(set(q.options)) == 4, q.qid
        assert 0 <= q.answer < 4 and q.explanation and NO_ANSWER not in q.options, q.qid
    assert all(t.practice for t in TOPICS.values())


def test_every_student_gets_the_same_questions_in_the_same_order():
    first, second = build_quiz(seed=1), build_quiz(seed=999)
    assert [(i.qid, i.options) for i in first] == [(i.qid, i.options) for i in second]
    assert [i.qid for i in first] == list(QUIZ_QUESTION_IDS)
    assert all(i.correct_option in i.options for i in first)
    assert [(i.qid, i.options) for i in items_from_ids(list(QUIZ_QUESTION_IDS))] == [(i.qid, i.options) for i in first]


def test_marking_no_answer_counts_as_incorrect():
    items = build_quiz()
    answers = {i.qid: i.correct_option for i in items[:9]}
    answers[items[9].qid] = NO_ANSWER
    answers[items[10].qid] = next(o for o in items[10].options if o != items[10].correct_option)
    result = mark(items, answers)
    assert (result.correct, result.total) == (9, 15) and result.percent == Decimal("60.0")
    assert sum(1 for r in result.responses if r["chosen"] is None) == 5
    assert topic_scores_from_responses(result.responses) == result.topic_scores


@pytest.mark.parametrize("hr, correct, expected", [(80, 12, 92), (100, 15, 115), (0, 0, 0), (84, 15, 99), (55, 3, 58)])
def test_final_score_is_hr_plus_ml_dl_marks(hr, correct, expected):
    assert final_score(hr, correct, 15) == expected
    assert final_max(15) == 115
    assert final_label(hr, correct, 15) == f"{expected} / 115"


@pytest.mark.parametrize("hr, correct, category", [(84, 15, "B"), (85, 0, "A"), (54, 15, "D"), (70, 0, "B")])
def test_category_comes_from_the_hr_score_only(hr, correct, category):
    # 84 + 15 = 99 is still B: the ML/DL marks never change the readiness category.
    assert readiness_category(hr).code == category
    assert final_score(hr, correct, 15) == hr + correct


def test_without_ml_dl_questions_final_equals_hr_out_of_100():
    assert final_score(84) == 84 and final_max(None) == 100 and final_label(84) == "84 / 100"
    with pytest.raises(ScoreValidationError):
        final_score(80, 16, 15)
    with pytest.raises(ScoreValidationError):
        final_score(101, 5, 15)


def test_percent_and_topic_rows():
    assert percent(1, 16) == Decimal("6.3")
    rows = topic_rows({"ml": {"correct": 7, "total": 8}, "dl": {"correct": 2, "total": 7}})
    assert rows[0]["key"] == "dl" and rows[0]["weak"] and rows[0]["practice"]
    assert not rows[1]["weak"]


def _pdf_text(quiz_correct: int | None):
    from src.feedback_generator import build_context, generate_template_feedback
    from src.report_generator import build_feedback_pdf, report_data_from_records
    from tests.test_reports import RUBRIC, STUDENT

    values = [11, 7, 9, 12, 10, 7, 8, 4]   # HR 68 -> Category C
    evidence = [{"criterion_key": c.key, "score": v, "maximum_score": c.max_score, "observation": "Specific example.",
                 "candidate_evidence": ""} for c, v in zip(RUBRIC, values)]
    items = build_quiz()
    asked = quiz_correct is not None
    responses = mark(items, {i.qid: i.correct_option for i in items[: quiz_correct or 0]}).responses if asked else []
    hr = sum(values)
    total = 15 if asked else None
    assessment = {"total_score": hr, "final_score": final_score(hr, quiz_correct, total), "final_max": final_max(total),
                  "readiness_category": readiness_category(hr).code, "quiz_correct": quiz_correct, "quiz_total": total,
                  "quiz_responses": responses, "target_role": "Data Analyst", "assessment_date": "2026-12-01",
                  "attempt_number": 1}
    content, _ = generate_template_feedback(build_context(assessment, evidence, []))
    data = report_data_from_records(organisation_name="Org", student=STUDENT, assessment=assessment,
                                    evidence_rows=evidence, content=content, trainer_name="T")
    with pymupdf.open(stream=build_feedback_pdf(data), filetype="pdf") as doc:
        return " ".join(" ".join(p.get_text() for p in doc).split()), content


def test_pdf_shows_final_out_of_115_with_both_parts():
    text, content = _pdf_text(6)   # 68 + 6 = 74 / 115, category C from HR 68
    assert "74 / 115" in text and "Category C" in text
    assert "HR interview score 68 / 100" in text and "ML/DL questions 6 / 15" in text
    assert "Questions to revise" in text and "Correct answer:" in text
    assert "out of 115" in text and "based on the HR score out of 100" in text
    quiz_dev = next(d for d in content.development_areas if d.point.startswith("ML/DL concepts"))
    assert "6 of 15" in quiz_dev.point and quiz_dev.evidence and quiz_dev.recommended_action
    assert "final score was 74/115" in content.summary


def test_strong_ml_dl_result_becomes_a_strength():
    _, content = _pdf_text(13)
    assert any(s.point.startswith("ML/DL concepts: answered 13 of 15") for s in content.strengths)


def test_pdf_without_ml_dl_questions_is_out_of_100():
    text, content = _pdf_text(None)
    assert "68 / 100" in text and "/ 115" not in text
    assert "without the ML/DL questions" in text and "Questions to revise" not in text
    assert "final score was 68/100" in content.summary
