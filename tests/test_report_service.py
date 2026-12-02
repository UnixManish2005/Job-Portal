"""Report service: single PDF and ZIP building from saved records (fake Supabase)."""

from __future__ import annotations

import io
import zipfile

import pymupdf
import pytest
import streamlit as st

from src.database import CLIENT_KEY
from src.feedback_generator import FeedbackContent, Observation
from src.scoring import RUBRIC, readiness_category
from tests.fakes import seeded_client


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://demo-project.supabase.co")
    monkeypatch.setenv("SUPABASE_ANON_KEY", "test-anon-key")
    from config.settings import get_settings

    get_settings.cache_clear()
    fake, trainer_id = seeded_client()
    st.session_state[CLIENT_KEY] = fake
    for i, student in enumerate(fake.db.tables["students"]):
        aid = fake.db.create_assessment({
            "student_id": student["student_id"], "target_role": student["target_role"],
            "scores": [{"criterion_key": c.key, "score": c.max_score - i} for c in RUBRIC],
        })
        content = FeedbackContent(summary="Summary.", strengths=[Observation(point="Clear", evidence="Gave an example")],
                                  reassessment_recommendation="Two weeks.")
        fake.db.insert("feedback_reports", {
            "assessment_id": aid, "content": content.model_dump(), "source": "template",
            "status": "approved" if i == 0 else "draft", "approved_by": trainer_id if i == 0 else None,
            "approved_at": "2026-12-02T10:00:00+00:00" if i == 0 else None,
        })
    yield fake
    get_settings.cache_clear()
    st.session_state.pop(CLIENT_KEY, None)


def test_single_report_includes_logo_and_status(client):
    from src.report_service import build_assessment_report

    approved_id = client.db.tables["feedback_reports"][0]["assessment_id"]
    generated = build_assessment_report(approved_id)
    assert generated.approved and generated.filename.endswith("_approved.pdf")
    with pymupdf.open(stream=generated.pdf, filetype="pdf") as doc:
        assert doc[0].get_images(), "organisation logo should be on page 1"


def test_report_none_when_not_created(client):
    from src.report_service import build_assessment_report

    other = client.db.create_assessment({
        "student_id": client.db.tables["students"][0]["student_id"], "target_role": "Data Analyst",
        "scores": [{"criterion_key": c.key, "score": 1} for c in RUBRIC],
    })
    assert build_assessment_report(other) is None


def test_zip_contains_only_approved_by_default(client):
    from src.report_service import build_reports_zip

    data, count, problems = build_reports_zip()
    assert count == 1 and not problems
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert len(names) == 1 and names[0].endswith("_approved.pdf")
    _, all_count, _ = build_reports_zip(approved_only=False)
    assert all_count == 2


def test_scores_in_pdf_match_records(client):
    from src.report_service import build_assessment_report

    aid = client.db.tables["feedback_reports"][0]["assessment_id"]
    total = next(a for a in client.db.tables["assessments"] if a["assessment_id"] == aid)["total_score"]
    assert readiness_category(total).code == "A"
    with pymupdf.open(stream=build_assessment_report(aid).pdf, filetype="pdf") as doc:
        assert f"{total} / 100" in doc[0].get_text()
