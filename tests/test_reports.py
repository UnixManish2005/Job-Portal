"""PDF report generation."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from src.feedback_generator import build_context, generate_template_feedback
from src.report_generator import build_feedback_pdf, report_data_from_records, report_filename
from src.scoring import RUBRIC, readiness_category

STUDENT = {"student_code": "STU-00001", "full_name": "Aarav Demo", "email": "aarav.demo@example.com",
           "college": "Demo Institute of Technology", "course": "MCA", "graduation_year": 2026}


LOGO = str(Path(__file__).resolve().parents[1] / "assets" / "organisation_logo.png")


def build(values, approved=False, notes="Good progress & keep going <practise daily>.", logo=None):
    evidence = [{"criterion_key": c.key, "score": v, "maximum_score": c.max_score,
                 "observation": f"Observed {c.name.lower()} with a specific example.", "candidate_evidence": ""}
                for c, v in zip(RUBRIC, values)]
    total = sum(values)
    assessment = {"total_score": total, "readiness_category": readiness_category(total).code,
                  "target_role": "Data Analyst", "assessment_date": "2026-12-01", "attempt_number": 2,
                  "overall_notes": notes}
    content, _ = generate_template_feedback(build_context(assessment, evidence, [], None, STUDENT["full_name"]))
    report_row = {"status": "approved", "approved_at": "2026-12-02T10:00:00+00:00"} if approved else {"status": "draft"}
    data = report_data_from_records(organisation_name="Demo Training Organisation", student=STUDENT,
                                    assessment=assessment, evidence_rows=evidence, content=content,
                                    trainer_name="Demo Trainer", report_row=report_row, approver_name="Demo Trainer",
                                    logo_path=logo)
    return data, build_feedback_pdf(data)


def text_of(pdf: bytes) -> str:
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        return "\n".join(page.get_text() for page in doc)


def test_pdf_is_valid_and_contains_required_sections():
    _, pdf = build([11, 7, 9, 12, 10, 7, 8, 4])
    assert pdf.startswith(b"%PDF")
    text = text_of(pdf)
    for heading in ("Demo Training Organisation", "Job Readiness Feedback Report", "Assessment summary",
                    "Score breakdown", "Resume review", "Behavioural interview observations",
                    "Communication assessment", "Strengths", "Areas requiring improvement", "Improvement plan",
                    "Trainer comments", "Reassessment recommendation", "STU-00001", "Data Analyst", "2026-12-01"):
        assert heading in text, heading


def test_pdf_shows_score_and_category_from_records():
    _, pdf = build([11, 7, 9, 12, 10, 7, 8, 4])  # 68 -> C
    text = " ".join(text_of(pdf).split())  # long names wrap inside table cells
    assert "68 / 100" in text
    assert "Category C: Focused Preparation Required" in text
    for c in RUBRIC:
        assert c.name in text


def test_page_numbers_on_every_page():
    _, pdf = build([11, 7, 9, 12, 10, 7, 8, 4])
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        total = doc.page_count
        for i, page in enumerate(doc, start=1):
            assert f"Page {i} of {total}" in page.get_text()


def test_draft_watermark_only_on_drafts():
    _, draft = build([11, 7, 9, 12, 10, 7, 8, 4])
    _, final = build([11, 7, 9, 12, 10, 7, 8, 4], approved=True)
    assert "DRAFT" in text_of(draft)
    assert "NOT YET APPROVED" not in text_of(final)
    assert "Approved by Demo Trainer" in text_of(final)


def test_special_characters_are_escaped():
    _, pdf = build([11, 7, 9, 12, 10, 7, 8, 4], notes="Use <b>bold</b> & 'quotes'")
    assert "<b>bold</b>" in text_of(pdf)


def test_final_score_note_and_disclaimer_present():
    text = " ".join(text_of(build([14, 9, 14, 18, 14, 9, 9, 5])[1]).split())
    assert "without the ML/DL questions, so the final score is the HR score out of 100" in text
    assert "not a guarantee of employment" in text


@pytest.mark.parametrize("approved, suffix", [(False, "draft"), (True, "approved")])
def test_filename(approved, suffix):
    data, _ = build([11, 7, 9, 12, 10, 7, 8, 4], approved=approved)
    assert report_filename(data) == f"feedback_STU-00001_mock2_2026-12-01_{suffix}.pdf"


def test_logo_appears_on_first_page_only():
    _, pdf = build([11, 7, 9, 12, 10, 7, 8, 4], logo=LOGO)
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        assert len(doc[0].get_images()) == 1
        assert all(len(page.get_images()) == 0 for page in list(doc)[1:])


def test_missing_or_broken_logo_never_breaks_the_report(tmp_path):
    broken = tmp_path / "logo.png"
    broken.write_bytes(b"not an image")
    for logo in (None, str(tmp_path / "missing.png"), str(broken)):
        _, pdf = build([11, 7, 9, 12, 10, 7, 8, 4], logo=logo)
        assert pdf.startswith(b"%PDF")


def test_logo_setting_resolution(tmp_path):
    from config.settings import resolve_logo_path

    assert resolve_logo_path("assets/organisation_logo.png").endswith("organisation_logo.png")
    assert resolve_logo_path("assets/does_not_exist.png") is None
    assert resolve_logo_path("README.md") is None  # not an image
    assert resolve_logo_path("") is None
