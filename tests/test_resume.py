"""Resume validation, PDF/DOCX extraction, section detection and screening checks."""

from __future__ import annotations

import io
import zipfile
from datetime import date
from pathlib import Path

import pytest

from src.resume_analyzer import (
    AIResumeReview,
    EvidencePoint,
    ExtractionResult,
    ResumeFileError,
    analyse_dates,
    analyse_resume,
    build_editable_review,
    detect_sections,
    extract_contacts,
    extract_text,
    quote_found,
    role_alignment,
    split_projects,
    validate_resume_file,
    verify_ai_review,
)

SAMPLES = Path(__file__).resolve().parents[1] / "assets" / "sample_resumes"
TODAY = date(2026, 12, 2)
MB = 1_048_576


@pytest.fixture(scope="module", autouse=True)
def sample_files():
    if not (SAMPLES / "sample_resume_data_analyst.pdf").exists():
        import subprocess
        import sys

        subprocess.run([sys.executable, str(SAMPLES.parents[1] / "scripts" / "generate_sample_resumes.py")], check=True)


def read(name: str) -> bytes:
    return (SAMPLES / name).read_bytes()


# -- validation ----------------------------------------------------------------

def test_rejects_unsupported_extension():
    with pytest.raises(ResumeFileError, match="PDF"):
        validate_resume_file("resume.txt", b"hello", 5 * MB)


def test_rejects_empty_and_oversized_files():
    with pytest.raises(ResumeFileError, match="empty"):
        validate_resume_file("resume.pdf", b"", 5 * MB)
    with pytest.raises(ResumeFileError, match="limit"):
        validate_resume_file("resume.pdf", b"%PDF" + b"0" * (6 * MB), 5 * MB)


def test_rejects_disguised_files():
    with pytest.raises(ResumeFileError, match="valid PDF"):
        validate_resume_file("resume.pdf", b"MZ fake executable", 5 * MB)
    with pytest.raises(ResumeFileError, match="valid Word"):
        validate_resume_file("resume.docx", b"%PDF-1.4 not a docx", 5 * MB)


def test_rejects_macro_documents():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("word/document.xml", "<xml/>")
        z.writestr("word/vbaProject.bin", "macro")
    with pytest.raises(ResumeFileError, match="macros"):
        validate_resume_file("resume.docx", buffer.getvalue(), 5 * MB)


def test_extension_is_case_insensitive():
    assert validate_resume_file("Resume.PDF", read("sample_resume_data_analyst.pdf"), 5 * MB)[0] == ".pdf"


# -- extraction ----------------------------------------------------------------

@pytest.mark.parametrize("name", ["sample_resume_data_analyst.pdf", "sample_resume_data_analyst.docx"])
def test_extracts_pdf_and_docx(name):
    result = extract_text(name, read(name))
    assert result.has_text_layer
    assert "Retail Sales Dashboard" in result.text
    assert "aarav.demo@example.com" in result.text
    assert result.word_count > 150


def test_pdf_page_count():
    assert extract_text("a.pdf", read("sample_resume_data_analyst.pdf")).page_count == 1


def test_corrupt_pdf_gives_friendly_error():
    with pytest.raises(ResumeFileError):
        extract_text("broken.pdf", b"%PDF-1.4\n garbage without objects")


def test_docx_tables_and_header_detected():
    import docx

    document = docx.Document()
    document.sections[0].header.paragraphs[0].text = "header.person@example.com"
    document.add_paragraph("Education")
    table = document.add_table(rows=1, cols=2)
    table.rows[0].cells[0].text = "MCA"
    table.rows[0].cells[1].text = "2026"
    buffer = io.BytesIO()
    document.save(buffer)
    result = extract_text("t.docx", buffer.getvalue())
    assert result.table_count == 1
    assert "header.person@example.com" in result.header_footer_text
    assert "MCA | 2026" in result.text


# -- section detection and checks -----------------------------------------------

def test_section_detection_handles_synonyms_and_case():
    text = "Jane\nCAREER OBJECTIVE:\nTo grow.\nAcademic Qualifications\nMCA 2026\nKey Skills\nSQL\nInternships\nIntern at X"
    sections = detect_sections(text)
    assert {"summary", "education", "skills", "experience"} <= set(sections)
    assert sections["education"].content == "MCA 2026"


def test_contact_extraction():
    text = "a.b@example.com | +91 98765 43210 | linkedin.com/in/someone | https://github.com/someone"
    contacts = extract_contacts(text)
    assert contacts["email"] == ["a.b@example.com"]
    assert contacts["phone"]
    assert contacts["linkedin"] and contacts["github"]


def test_date_issues():
    issues = analyse_dates("BSc 2025 - 2022\nIntern Jun 2025 - Aug 2025", graduation_year=2025, today=TODAY)
    assert any("ends before it starts" in i for i in issues)
    assert not analyse_dates("MCA 2024 - 2026", graduation_year=2026, today=TODAY)
    assert any("graduation year" in i for i in analyse_dates("MCA 2024 - 2025", graduation_year=2026, today=TODAY))


def test_month_ranges_compare_months():
    assert analyse_dates("Intern Aug 2025 - Jun 2025", today=TODAY)
    assert not analyse_dates("Intern Jun 2025 - Aug 2025", today=TODAY)


def test_project_contribution_detection():
    projects = split_projects(
        "Sales Dashboard\n• Built a Power BI dashboard for twelve months of retail sales data from three stores.\n"
        "• Cleaned the data in SQL and reduced weekly reporting time by 30%.\n"
        "Library App\nWe developed a library system in our team."
    )
    assert [p.title for p in projects] == ["Sales Dashboard", "Library App"]
    assert projects[0].personal_contribution and projects[0].has_outcome and not projects[0].issues()
    assert projects[1].team_language_only
    assert "describes the team's work without stating the student's own role" in projects[1].issues()


def test_role_alignment_is_presence_only():
    result = role_alignment("Skills: SQL, Excel, Power BI", "Data Analyst")
    assert {"sql", "excel", "power bi"} <= set(result["evidence_found"])
    assert "not 'lacks the skill'" in result["note"]


def test_full_analysis_strong_resume():
    extraction = extract_text("a.pdf", read("sample_resume_data_analyst.pdf"))
    review = analyse_resume(extraction, "Data Analyst", 2026, today=TODAY)
    statuses = {c.key: c.status for c in review.checklist}
    assert len(review.checklist) == 13
    assert statuses["contact"] == "present"
    assert statuses["github"] == "present" and statuses["linkedin"] == "present"
    assert statuses["projects"] == "partial"  # one team-only project
    assert statuses["role_alignment"] == "present"
    assert any("College Fest Website" in q for q in review.suggested_questions)


def test_full_analysis_weak_resume_flags_issues():
    extraction = extract_text("b.pdf", read("sample_resume_needs_work.pdf"))
    review = analyse_resume(extraction, "Python Developer", 2025, today=TODAY)
    statuses = {c.key: c.status for c in review.checklist}
    assert statuses["github"] == "missing" and statuses["linkedin"] == "missing"
    assert statuses["dates"] == "review"
    assert statuses["summary"] == "partial"  # generic objective
    assert any("Personal details" in f for f in review.formatting_issues)
    assert any("very short" in f for f in review.formatting_issues)


def test_scanned_pdf_flagged_for_ats():
    extraction = ExtractionResult(text="", file_type="pdf", page_count=1, image_count=1, has_text_layer=False,
                                  warnings=["Little or no text could be extracted."])
    review = analyse_resume(extraction, "Data Analyst", 2026, today=TODAY)
    assert any("Little or no text" in a for a in review.ats_issues)
    assert any("image" in a for a in review.ats_issues)


# -- AI review verification -----------------------------------------------------

def test_quote_verification():
    source = "Built a Power BI dashboard for 12 months of retail data."
    assert quote_found("Built a Power BI dashboard", source)
    assert not quote_found("Led a team of 20 engineers at Google", source)
    assert not quote_found("", source)


def test_unverified_ai_strengths_are_flagged():
    review = AIResumeReview(strengths=[
        EvidencePoint(point="Clear dashboard project", resume_quote="Built a Power BI dashboard"),
        EvidencePoint(point="Leadership experience", resume_quote="Led a team of 20 engineers"),
    ])
    checked, warnings = verify_ai_review(review, "Built a Power BI dashboard for 12 months of retail data.")
    assert "VERIFY" not in checked.strengths[0].point
    assert "VERIFY" in checked.strengths[1].point
    assert len(warnings) == 1


def test_editable_review_without_ai():
    extraction = extract_text("a.pdf", read("sample_resume_data_analyst.pdf"))
    review = analyse_resume(extraction, "Data Analyst", 2026, today=TODAY)
    editable = build_editable_review(review, None)
    assert set(editable) >= {"strengths", "gaps", "verification_areas", "improvements", "interview_questions"}
    assert editable["interview_questions"]
