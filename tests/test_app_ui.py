"""End-to-end UI tests using Streamlit's AppTest and an in-memory Supabase fake.

These drive the real app.py, views, components and services. Only the
Supabase network client is replaced (tests/fakes.py). Real RLS behaviour is
tested separately in tests/db/.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from src.auth import AUTH_KEY, TrainerSession
from src.database import CLIENT_KEY
from src.scoring import RUBRIC
from tests.fakes import seeded_client

APP = str(Path(__file__).resolve().parents[1] / "app.py")
PAGES = ["Dashboard", "Students", "Resume Screening", "HR Mock Interview", "Assessment History",
         "Feedback Reports", "Progress Tracking", "Settings"]


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://demo-project.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "test-anon-key")
    for var in ("AI_PROVIDER", "AI_API_KEY", "AI_MODEL", "GEMINI_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    from config.settings import get_settings

    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def signed_in():
    client, trainer_id = seeded_client()
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state[CLIENT_KEY] = client
    at.session_state[AUTH_KEY] = TrainerSession("user-1", "trainer@example.com", trainer_id, "Demo Trainer")
    return at, client


def button(at, label):
    matches = [b for b in at.button if b.label == label]
    assert matches, f"Button '{label}' not found. Buttons: {[b.label for b in at.button]}"
    return matches[0]


def assert_ok(at):
    assert not at.exception, [e.value for e in at.exception]
    errors = [e.value for e in at.error]
    assert not errors, errors


def test_setup_help_when_not_configured(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL")
    monkeypatch.delenv("SUPABASE_ANON_KEY")
    at = AppTest.from_file(APP).run()
    assert not at.exception
    assert any("Missing configuration" in e.value for e in at.error)


def test_service_role_key_is_rejected(monkeypatch):
    monkeypatch.setenv("SUPABASE_ANON_KEY", "sb_secret_abc123")
    at = AppTest.from_file(APP).run()
    assert any("service-role" in e.value for e in at.error)


def test_login_page_when_signed_out():
    at = AppTest.from_file(APP).run()
    assert not at.exception
    assert [b for b in at.button if b.label == "Sign in"]
    assert not [r for r in at.radio if r.label == "Navigation"], "Navigation must be hidden before sign-in"


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_empty_and_signed_in(page):
    at, _ = signed_in()
    at.session_state["nav"] = page
    at.run()
    assert_ok(at)


def test_add_student_validation_and_success():
    at, client = signed_in()
    at.session_state["nav"] = "Students"
    at.run()
    button(at, "Add student").click().run()
    assert any("Please fix" in e.value for e in at.error)  # empty form rejected
    inputs = {t.label: t for t in at.text_input}
    inputs["Full name *"].input("Rohan Example")
    inputs["Email *"].input("rohan.example@example.com")
    inputs["College / institute *"].input("Example University")
    inputs["Degree / course *"].input("BSc Computer Science")
    next(c for c in at.checkbox if c.label.startswith("The student has agreed")).check()
    button(at, "Add student").click().run()
    assert_ok(at)
    assert len(client.db.tables["students"]) == 3
    assert client.db.tables["students"][-1]["email"] == "rohan.example@example.com"


def test_full_flow_interview_report_progress():
    at, client = signed_in()
    student = client.db.tables["students"][0]
    at.session_state["nav"] = "HR Mock Interview"
    at.session_state["iv_student_id"] = student["student_id"]
    at.run()
    assert_ok(at)
    button(at, "Start interview").click().run()
    assert_ok(at)

    # Record a note on the first question and score every criterion with an observation.
    at.text_area(key=next(t.key for t in at.text_area if t.label == "Candidate response notes")).input(
        "Described final-year analytics project and internship.").run()
    scores = [12, 8, 12, 16, 12, 8, 8, 4]  # 80 -> B
    score_inputs = [n for n in at.number_input if n.label == "Score"]
    assert len(score_inputs) == len(RUBRIC)
    for widget, value in zip(score_inputs, scores):
        widget.set_value(value)
    at.run()
    # Without ticked evidence the assessment cannot be saved.
    next(c for c in at.checkbox if c.label.startswith("I confirm these scores")).check().run()
    assert button(at, "Save assessment").disabled
    assert any("Tick at least one observation" in w.value for w in at.warning)
    for picker in [m for m in at.multiselect if m.label.startswith("What did you observe")]:
        picker.select(picker.options[0][2:])  # first "went well" statement (AppTest needs the value, not the "✓ " label)
    at.run()
    assert_ok(at)
    # The 15 ML/DL questions must be ticked before saving: 12 correct, 3 "no answer".
    assert button(at, "Save assessment").disabled
    assert any("ML/DL question" in w.value for w in at.warning)
    from src.technical_bank import NO_ANSWER

    session = at.session_state["interview"]
    token = at.session_state["interview_token"]
    items = session.quiz_items()
    assert len(items) == 15
    tab_labels_before = [t.label for t in at.tabs]
    for n, item in enumerate(items):
        at.radio(key=f"quiz_{token}_{item.qid}").set_value(item.correct_option if n < 12 else NO_ANSWER)
    at.run()
    assert_ok(at)
    # Ticking answers must not rename any tab (a renamed tab set makes Streamlit jump back to the first tab).
    assert [t.label for t in at.tabs] == tab_labels_before
    assert "2. ML/DL questions" in tab_labels_before
    assert any("Final score 92 / 115" in m.value for m in at.markdown)
    button(at, "Save assessment").click().run()
    assert_ok(at)

    assessments = client.db.tables["assessments"]
    assert len(assessments) == 1
    a = assessments[0]
    assert a["total_score"] == 80 and (a["quiz_correct"], a["quiz_total"]) == (12, 15)
    assert (a["final_score"], a["final_max"], a["readiness_category"]) == (92, 115, "B")  # 80 + 12; category from HR
    assert len(client.db.tables["assessment_evidence"]) == 8
    from src.evidence_bank import EVIDENCE_OPTIONS

    for row in client.db.tables["assessment_evidence"]:  # ticked statements are stored as clean text
        assert row["candidate_evidence"] == EVIDENCE_OPTIONS[row["criterion_key"]]["positive"][0]
    assert len(client.db.tables["assessment_answers"]) == 1
    assert at.session_state["nav"] == "Feedback Reports"

    # The report is drafted automatically on save; the trainer only reviews and approves.
    reports = client.db.tables["feedback_reports"]
    assert len(reports) == 1 and reports[0]["status"] == "draft" and reports[0]["source"] == "template"
    at.run()
    assert_ok(at)
    assert [d for d in at.get("download_button") if "DRAFT" in d.proto.label]
    assert not client.db.tables["improvement_actions"]
    next(c for c in at.checkbox if c.label.startswith("I have read this report")).check().run()
    button(at, "✅ Approve report").click().run()
    assert_ok(at)
    assert client.db.tables["feedback_reports"][0]["status"] == "approved"
    assert [d for d in at.get("download_button") if d.proto.label == "Download approved PDF"]
    actions = client.db.tables["improvement_actions"]
    assert actions, "Approving should add the improvement plan to the action tracker"
    assert all(a["due_date"] for a in actions)

    # Scores are untouched by report generation.
    assert client.db.tables["assessments"][0]["total_score"] == 80

    # Bulk ZIP of approved reports on the Feedback Reports page.
    button(at, "Prepare ZIP of 1 report(s)").click().run()
    assert_ok(at)
    zips = [d for d in at.get("download_button") if "Download ZIP (1 PDFs)" in d.proto.label]
    assert zips

    # Per-student PDF on the profile page.
    at.session_state["nav"] = "Students"
    at.session_state["selected_student_id"] = student["student_id"]
    at.run()
    assert_ok(at)
    button(at, "Prepare PDF").click().run()
    assert_ok(at)
    assert [d for d in at.get("download_button") if d.proto.label == "⬇ Download PDF"]

    # Every page renders with data present.
    for page in PAGES:
        at.session_state["nav"] = page
        at.session_state["pt_student_id"] = student["student_id"]
        at.session_state["rs_student_id"] = student["student_id"]
        at.run()
        assert_ok(at)


def test_cannot_save_with_missing_scores():
    at, client = signed_in()
    at.session_state["nav"] = "HR Mock Interview"
    at.session_state["iv_student_id"] = client.db.tables["students"][0]["student_id"]
    at.run()
    button(at, "Start interview").click().run()
    assert any("Score every criterion" in w.value for w in at.warning)
    assert not [b for b in at.button if b.label == "Save assessment"]
    assert not client.db.tables["assessments"]


def test_draft_save_and_resume():
    at, client = signed_in()
    sid = client.db.tables["students"][1]["student_id"]
    at.session_state["nav"] = "HR Mock Interview"
    at.session_state["iv_student_id"] = sid
    at.run()
    button(at, "Start interview").click().run()
    at.text_area(key=next(t.key for t in at.text_area if t.label == "Candidate response notes")).input("Draft note").run()
    button(at, "💾 Save draft").click().run()
    assert_ok(at)
    assert len(client.db.tables["assessment_drafts"]) == 1

    # A fresh browser session for the same trainer offers to resume the draft.
    at2 = AppTest.from_file(APP, default_timeout=60)
    at2.session_state[CLIENT_KEY] = client
    at2.session_state[AUTH_KEY] = at.session_state[AUTH_KEY]
    at2.session_state["nav"] = "HR Mock Interview"
    at2.session_state["iv_student_id"] = sid
    at2.run()
    button(at2, "Resume unfinished interview").click().run()
    assert_ok(at2)
    assert any(t.value == "Draft note" for t in at2.text_area)


def test_resume_upload_and_screening(tmp_path):
    at, client = signed_in()
    from src.student_service import upload_resume  # noqa: F401  (import check)

    sample = Path(__file__).resolve().parents[1] / "assets" / "sample_resumes" / "sample_resume_data_analyst.pdf"
    student = client.db.tables["students"][0]
    # Upload through the service layer with the fake client in a Streamlit-free context.
    import streamlit as st

    st.session_state[CLIENT_KEY] = client
    record, extraction = upload_resume(student["student_id"], sample.name, sample.read_bytes(), "trainer")
    assert record["storage_path"].startswith(student["student_id"] + "/")
    assert record["storage_path"] in client.db.files
    assert extraction.word_count > 100

    at.session_state["nav"] = "Resume Screening"
    at.session_state["rs_student_id"] = student["student_id"]
    at.run()
    assert_ok(at)
    next(c for c in at.checkbox if c.label.startswith("I have reviewed these points")).check().run()
    button(at, "Approve review").click().run()
    assert_ok(at)
    reviews = client.db.tables["resume_reviews"]
    assert len(reviews) == 1 and reviews[0]["status"] == "approved"
    assert reviews[0]["final_review"]["interview_questions"]


def test_interview_uses_fixed_core_questions():
    from src.question_bank import CORE_QUESTION_TEXTS

    at, client = signed_in()
    at.session_state["nav"] = "HR Mock Interview"
    at.session_state["iv_student_id"] = client.db.tables["students"][0]["student_id"]
    at.run()
    assert not at.multiselect, "Trainers no longer pick questions"
    button(at, "Start interview").click().run()
    assert_ok(at)
    asked = [e.label for e in at.expander if any(e.label.endswith(t) for t in CORE_QUESTION_TEXTS)]
    assert len(asked) == len(CORE_QUESTION_TEXTS) == 8
    assert not [b for b in at.button if b.label == "Add question"]


def test_old_assessment_without_report_can_be_created():
    at, client = signed_in()
    from src.scoring import RUBRIC

    aid = client.db.create_assessment({
        "student_id": client.db.tables["students"][0]["student_id"], "target_role": "Data Analyst",
        "scores": [{"criterion_key": c.key, "score": c.max_score, "observation": "Specific example given."} for c in RUBRIC],
    })
    at.session_state["nav"] = "Feedback Reports"
    at.session_state["fr_assessment_id"] = aid
    at.run()
    button(at, "Create the report from my notes").click().run()
    assert_ok(at)
    assert client.db.tables["feedback_reports"][0]["assessment_id"] == aid


def test_pages_render_with_free_ai_provider_configured(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "gemini")
    monkeypatch.setenv("AI_API_KEY", "test-gemini-key")
    from config.settings import get_settings

    get_settings.cache_clear()
    at, client = signed_in()
    from src.resume_analyzer import extract_text  # noqa: F401
    sample = Path(__file__).resolve().parents[1] / "assets" / "sample_resumes" / "sample_resume_data_analyst.pdf"
    import streamlit as st
    from src.student_service import upload_resume

    st.session_state[CLIENT_KEY] = client
    upload_resume(client.db.tables["students"][0]["student_id"], sample.name, sample.read_bytes(), "trainer")
    at.session_state["rs_student_id"] = client.db.tables["students"][0]["student_id"]
    for page in ("Resume Screening", "Settings", "Dashboard"):
        at.session_state["nav"] = page
        at.run()
        assert_ok(at)
    at.session_state["nav"] = "Resume Screening"
    at.run()
    assert [b for b in at.button if b.label == "Generate AI suggestions"]
    assert any("Google Gemini" in c.value for c in at.caption)


def test_quick_evidence_fixes_an_existing_report():
    """Reports drafted before evidence ticks existed can be fixed with one tick per point."""
    from src.feedback_generator import MISSING_EVIDENCE
    from src.report_service import create_initial_report

    at, client = signed_in()
    import streamlit as st

    st.session_state[CLIENT_KEY] = client
    aid = client.db.create_assessment({
        "student_id": client.db.tables["students"][0]["student_id"], "target_role": "Data Analyst",
        "scores": [{"criterion_key": c.key, "score": v} for c, v in zip(RUBRIC, [6, 4, 7, 9, 13, 9, 9, 5])],
    })
    create_initial_report(aid, "trainer")
    content = client.db.tables["feedback_reports"][0]["content"]
    missing = [i for i in content["strengths"] + content["development_areas"] if i["evidence"] == MISSING_EVIDENCE]
    assert missing

    at.session_state["nav"] = "Feedback Reports"
    at.session_state["fr_assessment_id"] = aid
    at.run()
    assert not at.exception
    assert any("still need evidence" in e.value for e in at.error)
    assert button(at, "✅ Approve report").disabled
    pickers = [m for m in at.multiselect if " — " in m.label]
    assert len(pickers) == len(missing)
    for picker in pickers:
        picker.select(picker.options[0][2:])  # value without the "✓ "/"△ " display prefix
    at.run()
    button(at, f"Save evidence ({len(missing)} of {len(missing)})").click().run()
    assert_ok(at)
    saved = client.db.tables["feedback_reports"][0]["content"]
    assert all(i["evidence"] != MISSING_EVIDENCE for i in saved["strengths"] + saved["development_areas"])
    next(c for c in at.checkbox if c.label.startswith("I have read this report")).check().run()
    assert not button(at, "✅ Approve report").disabled


def test_interview_without_ml_dl_questions_is_out_of_100():
    at, client = signed_in()
    at.session_state["nav"] = "HR Mock Interview"
    at.session_state["iv_student_id"] = client.db.tables["students"][1]["student_id"]
    at.run()
    next(c for c in at.checkbox if c.label.startswith("Also ask the 15 ML/DL questions")).uncheck()
    button(at, "Start interview").click().run()
    assert_ok(at)
    assert not at.session_state["interview"].quiz_enabled
    for widget, value in zip([n for n in at.number_input if n.label == "Score"], [12, 8, 12, 16, 12, 8, 8, 4]):
        widget.set_value(value)
    at.run()
    for picker in [m for m in at.multiselect if m.label.startswith("What did you observe")]:
        picker.select(picker.options[0][2:])
    at.run()
    next(c for c in at.checkbox if c.label.startswith("I confirm these scores")).check().run()
    assert any("Final score 80 / 100" in m.value for m in at.markdown)
    button(at, "Save assessment").click().run()
    assert_ok(at)
    a = client.db.tables["assessments"][0]
    assert (a["final_score"], a["final_max"], a["quiz_total"]) == (80, 100, None)
