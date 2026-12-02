"""Interview session logic, payload building, input validation, settings and AI redaction."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest

from config.settings import _looks_like_service_role_key
from src.ai_client import redact_pii
from src.interview_engine import (
    STAGES,
    InterviewSession,
    Question,
    build_assessment_payload,
    default_question_bank,
    questions_by_stage,
    questions_from_rows,
    stage_for_elapsed,
)
from src.question_bank import STANDARD_QUESTIONS
from src.scoring import RUBRIC, ScoreValidationError
from src.validators import ValidationError, clean_text, safe_filename, validate_student

TODAY = date(2026, 12, 2)


# -- interview engine ------------------------------------------------------------

def test_question_bank_matches_specification():
    texts = {q.text for q in STANDARD_QUESTIONS}
    for required in ("Tell me about yourself.", "Walk me through your resume.", "Tell me about a disagreement with a teammate.",
                     "What would you do if you noticed an ethical or confidentiality issue?", "Why should we hire you?",
                     "Do you have any questions for the interviewer?"):
        assert required in texts
    assert len(STANDARD_QUESTIONS) == 21


def test_stages_cover_fifteen_minutes():
    assert STAGES[0].start_min == 0 and STAGES[-1].end_min == 15
    for a, b in zip(STAGES, STAGES[1:]):
        assert a.end_min == b.start_min
    assert stage_for_elapsed(0).key == "introduction"
    assert stage_for_elapsed(5).key == "behavioural"
    assert stage_for_elapsed(12.9).key == "situational_hr"
    assert stage_for_elapsed(25).key == "closing"


def test_core_question_set_is_fixed_and_covers_every_stage():
    from src.interview_engine import core_questions
    from src.question_bank import CORE_QUESTION_TEXTS

    qs = core_questions(default_question_bank())
    assert [q.text for q in qs] == list(CORE_QUESTION_TEXTS)
    assert len(qs) == 8
    assert all(questions_by_stage(qs)[s.key] for s in STAGES)
    standard = {q.text for q in STANDARD_QUESTIONS}
    assert set(CORE_QUESTION_TEXTS) <= standard


def test_core_questions_keep_database_ids():
    from src.interview_engine import core_questions

    rows = [{"question_id": f"id-{i}", "category": q.category, "question_text": q.text, "is_active": True,
             "display_order": q.display_order} for i, q in enumerate(STANDARD_QUESTIONS)]
    qs = core_questions(questions_from_rows(rows))
    assert all(q.question_id and q.question_id.startswith("id-") for q in qs)


def test_every_stage_has_questions():
    grouped = questions_by_stage(default_question_bank())
    assert all(grouped[s.key] for s in STAGES)


def test_questions_from_rows_filters_inactive():
    rows = [{"question_id": "1", "category": "hr", "question_text": "Why?", "is_active": True},
            {"question_id": "2", "category": "hr", "question_text": "Old?", "is_active": False},
            {"question_id": "3", "category": "technical", "question_text": "SQL?", "is_active": True}]
    assert [q.question_id for q in questions_from_rows(rows)] == ["1"]


def scored_session() -> InterviewSession:
    session = InterviewSession(student_id="s1", student_name="Demo", target_role="Data Analyst",
                               assessment_date=TODAY.isoformat())
    for c, v in zip(RUBRIC, [12, 8, 12, 16, 12, 8, 8, 4]):
        session.scores[c.key].score = v
        session.scores[c.key].observation = "  Clear example given.  "
    return session


def test_payload_excludes_total_and_cleans_text():
    session = scored_session()
    q = Question("q1", "behavioural", "Describe teamwork.", star_applicable=True, display_order=40)
    notes = session.notes_for(q)
    notes.candidate_response_notes = "Group project\x00 example"
    notes.star_elements = ["result", "situation", "bogus"]
    session.notes_for(Question("q2", "hr", "Why should we hire you?"))  # empty notes are not saved
    payload = build_assessment_payload(session)
    assert "total_score" not in payload and "readiness_category" not in payload
    assert sum(s["score"] for s in payload["scores"]) == 80
    assert payload["scores"][0]["observation"] == "Clear example given."
    assert len(payload["answers"]) == 1
    assert payload["answers"][0]["candidate_response_notes"] == "Group project example"
    assert payload["answers"][0]["star_elements"] == ["situation", "result"]


def test_payload_requires_every_score():
    session = scored_session()
    session.scores["etiquette"].score = None
    with pytest.raises(ScoreValidationError):
        build_assessment_payload(session)


def test_payload_rejects_future_date():
    session = scored_session()
    session.assessment_date = (date.today() + timedelta(days=2)).isoformat()
    with pytest.raises(ValueError):
        build_assessment_payload(session)


def test_session_round_trip_for_drafts():
    session = scored_session()
    session.start_timer(datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc))
    notes = session.notes_for(Question("q1", "introduction", "Tell me about yourself."))
    notes.positive_observations = "Structured"
    restored = InterviewSession.from_dict(session.to_dict())
    assert restored.score_values() == session.score_values()
    assert restored.answers["q1"].positive_observations == "Structured"
    assert restored.elapsed_minutes(datetime(2026, 12, 2, 10, 12, tzinfo=timezone.utc)) == pytest.approx(12)


def test_missing_evidence_listing():
    session = scored_session()
    session.scores["etiquette"].observation = ""
    assert session.missing_evidence() == ["Interview etiquette"]


# -- validation ------------------------------------------------------------------

VALID = {"full_name": "Aarav Demo", "email": "Aarav.Demo@Example.com", "phone": "+91 90000 00000",
         "college": "Demo Institute", "course": "MCA", "graduation_year": 2026, "target_role": "Data Analyst",
         "consent_recorded": True}


def test_valid_student_normalised():
    s = validate_student(VALID, today=TODAY)
    assert s.email == "aarav.demo@example.com"
    assert s.to_record()["consent_date"] == date.today().isoformat()


@pytest.mark.parametrize("field, value, message", [
    ("full_name", "A", "Full name"),
    ("email", "not-an-email", "email"),
    ("phone", "abc123", "Contact number"),
    ("graduation_year", 1990, "Graduation year"),
    ("target_role", "Astronaut", "target job role"),
    ("consent_recorded", False, "consented"),
])
def test_invalid_student_fields(field, value, message):
    with pytest.raises(ValidationError) as exc:
        validate_student(VALID | {field: value}, today=TODAY)
    assert any(message.lower() in e.lower() for e in exc.value.errors)


def test_phone_is_optional():
    assert validate_student(VALID | {"phone": ""}, today=TODAY).phone is None


def test_clean_text_and_filenames():
    assert clean_text("  hi\x07 there\n ") == "hi there"
    assert clean_text("abcdef", 3) == "abc"
    assert safe_filename("../../etc/passwd") == "passwd"
    assert safe_filename("My Resume (final)!.pdf") == "My Resume (final)_.pdf"


# -- settings and AI safety --------------------------------------------------------

def test_service_role_key_detection():
    import base64
    import json

    def jwt(role):
        body = base64.urlsafe_b64encode(json.dumps({"role": role}).encode()).decode().rstrip("=")
        return f"eyJhbGciOiJIUzI1NiJ9.{body}.signature"

    assert _looks_like_service_role_key(jwt("service_role"))
    assert not _looks_like_service_role_key(jwt("anon"))
    assert _looks_like_service_role_key("sb_secret_abc")
    assert not _looks_like_service_role_key("sb_publishable_abc")


def test_pii_redaction_keeps_dates():
    text = "Aarav Demo · aarav@example.com · +91 98765 43210 · BSc 2021-2024 · CGPA 8.1"
    out = redact_pii(text, ["Aarav Demo"])
    assert "Aarav" not in out and "example.com" not in out and "98765" not in out
    assert "2021-2024" in out and "8.1" in out


def test_quiz_is_part_of_session_drafts_and_payload():
    from src.technical_bank import NO_ANSWER, QUIZ_QUESTION_IDS

    session = scored_session()
    session.ensure_quiz()
    assert session.quiz_qids == list(QUIZ_QUESTION_IDS) and session.quiz_unanswered() == list(range(1, 16))
    with pytest.raises(ValueError, match="ML/DL question"):
        build_assessment_payload(session)
    items = session.quiz_items()
    for n, item in enumerate(items):
        session.quiz_answers[item.qid] = item.correct_option if n < 12 else NO_ANSWER
    restored = InterviewSession.from_dict(session.to_dict())   # survives a saved draft
    assert restored.quiz_qids == session.quiz_qids and restored.quiz_answers == session.quiz_answers
    payload = build_assessment_payload(restored)
    assert len(payload["quiz_responses"]) == 15
    assert sum(r["is_correct"] for r in payload["quiz_responses"]) == 12


def test_ml_dl_questions_can_be_switched_off():
    session = scored_session()
    session.ensure_quiz()
    session.quiz_enabled = False
    assert session.quiz_unanswered() == []
    assert build_assessment_payload(session)["quiz_responses"] == []
    assert InterviewSession.from_dict(session.to_dict()).quiz_enabled is False


def test_old_drafts_move_onto_the_fixed_questions():
    from src.technical_bank import QUIZ_QUESTION_IDS

    session = scored_session()
    session.quiz_qids = ["ml08", "dl10", "ml01"]               # e.g. from an earlier random-quiz draft
    session.quiz_answers = {"ml01": "labelled data (inputs with known outputs)", "dl10": "decision trees"}
    session.ensure_quiz()
    assert session.quiz_qids == list(QUIZ_QUESTION_IDS)
    assert session.quiz_answers == {"ml01": "labelled data (inputs with known outputs)"}
