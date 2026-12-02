"""Build downloadable feedback PDFs (single or ZIP) from saved records."""

from __future__ import annotations

import io
import logging
import zipfile
from dataclasses import dataclass
from typing import Any

from config.settings import get_settings
from src.assessment_service import get_assessment_bundle, list_assessments
from src.feedback_generator import FeedbackContent
from src.feedback_service import get_report, list_reports
from src.report_generator import build_feedback_pdf, report_data_from_records, report_filename

logger = logging.getLogger(__name__)


@dataclass
class GeneratedReport:
    assessment_id: str
    pdf: bytes
    filename: str
    approved: bool
    student_name: str


def pdf_for_bundle(bundle: dict[str, Any], report_row: dict[str, Any]) -> GeneratedReport:
    """Render the PDF for an assessment bundle and its saved feedback report row."""
    settings = get_settings()
    content = FeedbackContent.model_validate(report_row["content"])
    data = report_data_from_records(
        organisation_name=settings.organisation_name,
        student=bundle["student"],
        assessment=bundle["assessment"],
        evidence_rows=bundle["evidence"],
        content=content,
        trainer_name=(bundle["assessment"].get("trainers") or {}).get("full_name", ""),
        report_row=report_row,
        approver_name=(report_row.get("approver") or {}).get("full_name", ""),
        logo_path=settings.logo_path,
    )
    return GeneratedReport(
        assessment_id=bundle["assessment"]["assessment_id"],
        pdf=build_feedback_pdf(data),
        filename=report_filename(data),
        approved=data.approved,
        student_name=bundle["student"].get("full_name", ""),
    )


def build_assessment_report(assessment_id: str) -> GeneratedReport | None:
    """PDF for one assessment, or None if no feedback report has been saved yet."""
    report_row = get_report(assessment_id)
    if report_row is None:
        return None
    return pdf_for_bundle(get_assessment_bundle(assessment_id), report_row)


def build_reports_zip(assessment_ids: list[str] | None = None, approved_only: bool = True) -> tuple[bytes, int, list[str]]:
    """ZIP of feedback PDFs. Returns (zip bytes, number of PDFs, problems).

    By default every approved report is included. Draft reports are included
    only when ``approved_only`` is False, and are marked DRAFT inside the PDF.
    """
    reports = {r["assessment_id"]: r for r in list_reports()}
    wanted = assessment_ids if assessment_ids is not None else [a["assessment_id"] for a in list_assessments(limit=10000)]
    buffer = io.BytesIO()
    count, problems = 0, []
    used_names: set[str] = set()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for assessment_id in wanted:
            summary = reports.get(assessment_id)
            if summary is None or (approved_only and summary["status"] != "approved"):
                continue
            try:
                generated = build_assessment_report(assessment_id)
            except Exception as exc:  # keep going; report the problem to the trainer
                logger.warning("Could not build report for %s: %s", assessment_id, exc)
                problems.append(f"Assessment {assessment_id[:8]}: {exc}")
                continue
            if generated is None:
                continue
            name = generated.filename
            if name in used_names:  # same student, mock and date twice
                name = name.replace(".pdf", f"_{assessment_id[:6]}.pdf")
            used_names.add(name)
            archive.writestr(name, generated.pdf)
            count += 1
    return buffer.getvalue(), count, problems


def create_initial_report(assessment_id: str, trainer_id: str) -> list[str]:
    """Draft the feedback report from the trainer's own records right after an interview is saved.

    Uses the deterministic template (no AI), so every student's report is built the
    same way. Returns the draft's warnings (e.g. criteria without recorded evidence).
    """
    from src.feedback_generator import build_context, generate_template_feedback
    from src.feedback_service import save_report

    bundle = get_assessment_bundle(assessment_id)
    ctx = build_context(bundle["assessment"], bundle["evidence"], bundle["answers"], bundle["resume_review"],
                        bundle["student"].get("full_name", ""))
    content, warnings = generate_template_feedback(ctx)
    save_report(assessment_id, content, "template", None, trainer_id)
    return warnings
