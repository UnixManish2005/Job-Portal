"""Professional PDF feedback reports with ReportLab.

The PDF always takes scores from the assessment record (``criteria`` rows)
and narrative from the feedback content, so edits to wording can never
change a score. Reports that are not yet trainer-approved are clearly marked
as drafts on every page.
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    Image,
    KeepTogether,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from src.constants import APP_NAME
from src.feedback_generator import FeedbackContent
from src.scoring import (
    BAND_LABELS,
    CATEGORY_DISCLAIMER,
    FINAL_SCORE_FORMULA,
    RUBRIC_BY_KEY,
    band_for_score,
)

logger = logging.getLogger(__name__)

INK = colors.HexColor("#1F2937")
MUTED = colors.HexColor("#6B7280")
ACCENT = colors.HexColor("#0F4C5C")
RULE = colors.HexColor("#D1D5DB")
HEADER_BG = colors.HexColor("#EEF2F4")
CATEGORY_COLOURS = {"A": "#1B7F4D", "B": "#1D5FA8", "C": "#A86A0A", "D": "#B3261E"}


@dataclass
class CriterionRow:
    key: str
    name: str
    score: int
    max_score: int
    observation: str = ""


@dataclass
class ReportData:
    organisation_name: str
    student_code: str
    student_name: str
    student_email: str
    college: str
    course: str
    graduation_year: int | str
    target_role: str
    assessment_date: str
    attempt_number: int
    trainer_name: str
    total_score: int
    category_code: str
    category_label: str
    criteria: list[CriterionRow]
    content: FeedbackContent
    approved: bool = False
    approved_by: str = ""
    approved_at: str = ""
    generated_on: str = field(default_factory=lambda: date.today().isoformat())
    logo_path: str | None = None
    final_score: int | None = None          # HR score + correct ML/DL answers
    quiz_correct: int | None = None
    quiz_total: int | None = None
    quiz_responses: list[dict] = field(default_factory=list)

    @property
    def final(self) -> int:
        return int(self.final_score) if self.final_score is not None else int(self.total_score) + int(self.quiz_correct or 0)

    @property
    def final_max(self) -> int:
        return 100 + int(self.quiz_total or 0)


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    body = ParagraphStyle("Body", parent=base["Normal"], fontName="Helvetica", fontSize=10, leading=14,
                          textColor=INK, alignment=TA_LEFT, spaceAfter=4)
    return {
        "title": ParagraphStyle("Title", parent=body, fontName="Helvetica-Bold", fontSize=17, leading=21,
                                textColor=ACCENT, spaceAfter=2),
        "subtitle": ParagraphStyle("Subtitle", parent=body, fontSize=10, textColor=MUTED, spaceAfter=10),
        "h2": ParagraphStyle("H2", parent=body, fontName="Helvetica-Bold", fontSize=12.5, leading=16,
                             textColor=ACCENT, spaceBefore=12, spaceAfter=6),
        "h3": ParagraphStyle("H3", parent=body, fontName="Helvetica-Bold", fontSize=10.5, leading=14, spaceAfter=2),
        "body": body,
        "small": ParagraphStyle("Small", parent=body, fontSize=8.5, leading=11.5, textColor=MUTED),
        "cell": ParagraphStyle("Cell", parent=body, fontSize=9, leading=12, spaceAfter=0),
        "cell_bold": ParagraphStyle("CellBold", parent=body, fontName="Helvetica-Bold", fontSize=9, leading=12, spaceAfter=0),
        "bullet": ParagraphStyle("Bullet", parent=body, leftIndent=12, bulletIndent=2, spaceAfter=3),
        "evidence": ParagraphStyle("Evidence", parent=body, fontSize=9, leading=12.5, leftIndent=12,
                                   textColor=colors.HexColor("#374151"), spaceAfter=6),
    }


def _p(text: Any, style: ParagraphStyle) -> Paragraph:
    """Paragraph with user text safely escaped (ReportLab parses markup)."""
    safe = escape(str(text or "")).replace("\n", "<br/>")
    return Paragraph(safe, style)


class _NumberedCanvas(rl_canvas.Canvas):
    """Canvas that writes 'Page X of Y', a footer and an optional draft banner."""

    def __init__(self, *args, footer_left: str = "", draft: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_pages: list[dict] = []
        self._footer_left = footer_left
        self._draft = draft

    def showPage(self):  # noqa: N802 (ReportLab API)
        self._saved_pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved_pages)
        for state in self._saved_pages:
            self.__dict__.update(state)
            self._draw_footer(total)
            super().showPage()
        super().save()

    def _draw_footer(self, total: int) -> None:
        width, _ = A4
        self.saveState()
        self.setStrokeColor(RULE)
        self.setLineWidth(0.5)
        self.line(18 * mm, 15 * mm, width - 18 * mm, 15 * mm)
        self.setFont("Helvetica", 8)
        self.setFillColor(MUTED)
        self.drawString(18 * mm, 10 * mm, self._footer_left[:110])
        self.drawRightString(width - 18 * mm, 10 * mm, f"Page {self._pageNumber} of {total}")
        if self._draft:
            self.setFont("Helvetica-Bold", 8)
            self.setFillColor(colors.HexColor("#B3261E"))
            self.drawCentredString(width / 2, A4[1] - 10 * mm, "DRAFT — NOT YET APPROVED BY THE TRAINER")
        self.restoreState()


def _table(rows: list[list[Any]], col_widths: list[float], header: bool = True, zebra: bool = True) -> Table:
    table = Table(rows, colWidths=col_widths, repeatRows=1 if header else 0, hAlign="LEFT")
    style = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), HEADER_BG), ("LINEBELOW", (0, 0), (-1, 0), 0.8, ACCENT)]
    if zebra:
        for i in range(1 if header else 0, len(rows)):
            if i % 2 == 0:
                style.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#FAFAFA")))
    table.setStyle(TableStyle(style))
    return table


def _bullets(items: list[str], s: dict[str, ParagraphStyle]) -> list[Paragraph]:
    return [Paragraph(escape(str(i)), s["bullet"], bulletText="•") for i in items if str(i).strip()]


def _observations(items, s, empty_text: str, action_attr: str | None = None) -> list:
    if not items:
        return [_p(empty_text, s["small"])]
    flow = []
    for item in items:
        block = [Paragraph(escape(item.point), s["bullet"], bulletText="•")]
        if item.evidence:
            block.append(_p(f"Evidence: {item.evidence}", s["evidence"]))
        if action_attr and getattr(item, action_attr, ""):
            block.append(_p(f"Recommended action: {getattr(item, action_attr)}", s["evidence"]))
        flow.append(KeepTogether(block))
    return flow


def _logo_flowable(path: str | None, max_height: float = 18 * mm, max_width: float = 60 * mm):
    """Organisation logo scaled to fit, or None if missing/unreadable (never breaks the report)."""
    if not path:
        return None
    try:
        width_px, height_px = ImageReader(path).getSize()
        scale = min(max_height / height_px, max_width / width_px)
        logo = Image(path, width=width_px * scale, height=height_px * scale, mask="auto")
        logo.hAlign = "LEFT"
        return logo
    except Exception as exc:  # unreadable or unsupported image
        logger.warning("Organisation logo could not be loaded (%s): %s", path, exc)
        return None


def _quiz_section(data: ReportData, s: dict[str, ParagraphStyle], full_width: float) -> list:
    """ML/DL quiz: score per topic and the questions answered incorrectly (with correct answers)."""
    from src.technical_quiz import topic_rows, topic_scores_from_responses

    flow = [_p("ML/DL questions", s["h2"]),
            _p(f"{data.quiz_correct} of {data.quiz_total} questions answered correctly "
               f"({data.quiz_correct} marks, added to the HR score).", s["body"])]
    rows = [[_p("Topic", s["cell_bold"]), _p("Correct", s["cell_bold"]), _p("Suggested practice", s["cell_bold"])]]
    for r in topic_rows(topic_scores_from_responses(data.quiz_responses)):
        rows.append([_p(r["topic"], s["cell"]), _p(f"{r['correct']} / {r['total']}", s["cell"]),
                     _p(r["practice"] if r["weak"] else "—", s["cell"])])
    flow.append(_table(rows, [40 * mm, 20 * mm, full_width - 60 * mm]))
    flow = [KeepTogether(flow)]  # never leave the heading alone at the bottom of a page
    missed = [r for r in data.quiz_responses if not r.get("is_correct")]
    if missed:
        flow.append(Spacer(1, 4))
        flow.append(_p("Questions to revise", s["h3"]))
        for r in missed:
            flow.append(Paragraph(escape(r.get("question", "")), s["bullet"], bulletText="•"))
            flow.append(_p(f"Correct answer: {r.get('correct_option', '')}", s["evidence"]))
    return flow


def build_feedback_pdf(data: ReportData) -> bytes:
    """Render the report and return PDF bytes."""
    s = _styles()
    content = data.content
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=20 * mm,
        title=f"Job Readiness Feedback — {data.student_code}", author=data.organisation_name,
        subject="HR and behavioural mock interview feedback",
    )
    full_width = A4[0] - 36 * mm
    story: list = []

    # Heading: organisation logo (if configured) and name
    logo = _logo_flowable(data.logo_path)
    if logo is not None:
        story += [logo, Spacer(1, 4)]
    story.append(_p(data.organisation_name, s["subtitle"]))
    story.append(_p("Job Readiness Feedback Report", s["title"]))
    story.append(_p(f"{APP_NAME} · HR and behavioural mock interview {data.attempt_number} · "
                    f"Assessment date: {data.assessment_date}", s["subtitle"]))

    # Student information + assessment summary side by side
    info_rows = [
        [_p("Student ID", s["cell_bold"]), _p(data.student_code, s["cell"]),
         _p("Target role", s["cell_bold"]), _p(data.target_role, s["cell"])],
        [_p("Name", s["cell_bold"]), _p(data.student_name, s["cell"]),
         _p("Assessment date", s["cell_bold"]), _p(data.assessment_date, s["cell"])],
        [_p("College", s["cell_bold"]), _p(data.college, s["cell"]),
         _p("Mock interview", s["cell_bold"]), _p(f"#{data.attempt_number}", s["cell"])],
        [_p("Course", s["cell_bold"]), _p(f"{data.course} ({data.graduation_year})", s["cell"]),
         _p("Trainer", s["cell_bold"]), _p(data.trainer_name, s["cell"])],
    ]
    story.append(_table(info_rows, [26 * mm, full_width / 2 - 26 * mm, 30 * mm, full_width / 2 - 30 * mm],
                        header=False, zebra=False))
    story.append(Spacer(1, 8))

    # Score box
    colour = colors.HexColor(CATEGORY_COLOURS.get(data.category_code, "#1F2937"))
    score_style = ParagraphStyle("Score", parent=s["body"], fontName="Helvetica-Bold", fontSize=22, leading=26,
                                 textColor=colour)
    cat_style = ParagraphStyle("Cat", parent=s["body"], fontName="Helvetica-Bold", fontSize=12, leading=15,
                               textColor=colour)
    score_table = Table(
        [[_p(f"{data.final} / {data.final_max}", score_style),
          [_p(f"Category {data.category_code}: {data.category_label}", cat_style),
           _p(CATEGORY_DISCLAIMER, s["small"])]]],
        colWidths=[50 * mm, full_width - 50 * mm], hAlign="LEFT",
    )
    score_table.setStyle(TableStyle([
        ("BOX", (0, 0), (-1, -1), 0.8, colour), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    story.append(score_table)

    story.append(_p("Assessment summary", s["h2"]))
    story.append(_p(content.summary, s["body"]))

    # Score breakdown
    story.append(_p("Score breakdown", s["h2"]))
    rows = [[_p("Criterion", s["cell_bold"]), _p("Score", s["cell_bold"]), _p("Level", s["cell_bold"]),
             _p("Trainer observation", s["cell_bold"])]]
    for c in data.criteria:
        rows.append([
            _p(c.name, s["cell"]), _p(f"{c.score} / {c.max_score}", s["cell"]),
            _p(BAND_LABELS[band_for_score(c.score, c.max_score)], s["cell"]), _p(c.observation or "—", s["cell"]),
        ])
    rows.append([_p("HR interview score", s["cell_bold"]), _p(f"{data.total_score} / 100", s["cell_bold"]),
                 _p("", s["cell"]), _p(f"Sum of the criteria above · Category {data.category_code}: {data.category_label}",
                                       s["cell"])])
    if data.quiz_total:
        rows.append([_p("ML/DL questions", s["cell_bold"]), _p(f"{data.quiz_correct} / {data.quiz_total}", s["cell_bold"]),
                     _p("", s["cell"]), _p("1 mark per correct answer, asked in the interview", s["cell"])])
    rows.append([_p("Final score", s["cell_bold"]), _p(f"{data.final} / {data.final_max}", s["cell_bold"]), _p("", s["cell"]),
                 _p("HR score + ML/DL marks" if data.quiz_total else "HR score (no ML/DL questions asked)",
                    s["cell_bold"])])
    story.append(_table(rows, [52 * mm, 18 * mm, 22 * mm, full_width - 92 * mm]))
    story.append(_p(FINAL_SCORE_FORMULA + ". The readiness category is based on the HR score out of 100."
                    if data.quiz_total
                    else "This interview was recorded without the ML/DL questions, so the final score is the HR score "
                         "out of 100.", s["small"]))
    if data.quiz_total:
        story += _quiz_section(data, s, full_width)

    # Narrative sections
    story.append(_p("Resume review", s["h2"]))
    story += _observations(content.resume_observations, s, "No resume observations recorded.")

    story.append(_p("Behavioural interview observations", s["h2"]))
    story += _observations(content.behavioural_observations, s, "No question-level observations recorded.")

    story.append(_p("Communication assessment", s["h2"]))
    story.append(_p(content.communication_assessment or "No communication notes recorded.", s["body"]))

    story.append(_p("Strengths", s["h2"]))
    story += _observations(content.strengths, s, "No strengths recorded.")

    story.append(_p("Areas requiring improvement", s["h2"]))
    story += _observations(content.development_areas, s, "No development areas recorded.", "recommended_action")

    story.append(_p("Improvement plan", s["h2"]))
    if content.improvement_plan:
        plan_rows = [[_p("Action", s["cell_bold"]), _p("Priority", s["cell_bold"]), _p("Timeframe", s["cell_bold"])]]
        for item in content.improvement_plan:
            plan_rows.append([_p(item.action, s["cell"]), _p(item.priority.title(), s["cell"]), _p(item.timeframe, s["cell"])])
        story.append(_table(plan_rows, [full_width - 62 * mm, 20 * mm, 42 * mm]))
    else:
        story.append(_p("No improvement actions recorded.", s["small"]))

    if content.practice_activities:
        story.append(_p("Suggested practice activities", s["h2"]))
        story += _bullets(content.practice_activities, s)

    story.append(_p("Trainer comments", s["h2"]))
    story.append(_p(content.trainer_comments or "—", s["body"]))

    story.append(_p("Reassessment recommendation", s["h2"]))
    story.append(_p(content.reassessment_recommendation or "—", s["body"]))

    story.append(Spacer(1, 10))
    status = (f"Approved by {data.approved_by} on {data.approved_at}." if data.approved
              else "DRAFT: this report has not yet been approved by the trainer.")
    story.append(_p(f"{status} Generated on {data.generated_on}. This report covers HR and job-readiness "
                    "only and is intended to support the student's development.", s["small"]))

    footer = f"{data.organisation_name} · {data.student_code} · Assessment {data.assessment_date}"

    def make_canvas(*args, **kwargs):
        return _NumberedCanvas(*args, footer_left=footer, draft=not data.approved, **kwargs)

    doc.build(story, canvasmaker=make_canvas)
    return buffer.getvalue()


def report_data_from_records(
    *,
    organisation_name: str,
    student: dict[str, Any],
    assessment: dict[str, Any],
    evidence_rows: list[dict[str, Any]],
    content: FeedbackContent,
    trainer_name: str,
    report_row: dict[str, Any] | None = None,
    approver_name: str = "",
    logo_path: str | None = None,
) -> ReportData:
    """Assemble ReportData from database rows."""
    criteria = []
    for row in sorted(evidence_rows, key=lambda r: RUBRIC_BY_KEY[r["criterion_key"]].display_order):
        crit = RUBRIC_BY_KEY[row["criterion_key"]]
        criteria.append(CriterionRow(crit.key, crit.name, int(row["score"]), int(row["maximum_score"]),
                                     row.get("observation") or ""))
    from src.scoring import CATEGORY_BY_CODE

    category = CATEGORY_BY_CODE[assessment["readiness_category"]]
    approved = bool(report_row and report_row.get("status") == "approved")
    return ReportData(
        organisation_name=organisation_name,
        student_code=student.get("student_code", ""),
        student_name=student.get("full_name", ""),
        student_email=student.get("email", ""),
        college=student.get("college", ""),
        course=student.get("course", ""),
        graduation_year=student.get("graduation_year", ""),
        target_role=assessment.get("target_role", ""),
        assessment_date=str(assessment.get("assessment_date", "")),
        attempt_number=int(assessment.get("attempt_number") or 1),
        trainer_name=trainer_name,
        total_score=int(assessment["total_score"]),
        category_code=category.code,
        category_label=category.label,
        criteria=criteria,
        content=content,
        approved=approved,
        approved_by=approver_name if approved else "",
        approved_at=str((report_row or {}).get("approved_at") or "")[:10] if approved else "",
        logo_path=logo_path,
        final_score=int(assessment["final_score"]) if assessment.get("final_score") is not None else None,
        quiz_correct=assessment.get("quiz_correct"),
        quiz_total=assessment.get("quiz_total"),
        quiz_responses=list(assessment.get("quiz_responses") or []),
    )


def report_filename(data: ReportData) -> str:
    status = "approved" if data.approved else "draft"
    return f"feedback_{data.student_code}_mock{data.attempt_number}_{data.assessment_date}_{status}.pdf"
