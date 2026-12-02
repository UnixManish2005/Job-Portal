"""Resume extraction, rule-based screening and AI-assisted review.

Two layers:
1. Deterministic, rule-based checks (always available, fully testable):
   text extraction, section detection, the 13-point screening checklist,
   project-clarity checks, date consistency, ATS readability and basic
   formatting checks.
2. Optional AI review (OpenAI) that drafts strengths, gaps, verification areas,
   improvements and interview questions. Every AI "strength" must quote the
   resume; quotes that cannot be found in the resume are flagged.

Neither layer scores the student or judges employability. Skills are checked
for *presence and presentation only*; "no evidence found" never means
"lacks the skill".
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

from src.ai_client import AIClient, redact_pii
from src.constants import ALLOWED_RESUME_EXTENSIONS, MAX_EXTRACTED_TEXT_CHARS

# ---------------------------------------------------------------------------
# File validation and text extraction
# ---------------------------------------------------------------------------


class ResumeFileError(ValueError):
    """The uploaded file cannot be accepted; message is user-safe."""


@dataclass
class ExtractionResult:
    text: str
    file_type: Literal["pdf", "docx"]
    page_count: int
    image_count: int = 0
    table_count: int = 0
    has_text_layer: bool = True
    multi_column_pages: int = 0
    header_footer_text: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def word_count(self) -> int:
        return len(re.findall(r"\b\w+\b", self.text))


def validate_resume_file(filename: str, data: bytes, max_bytes: int) -> tuple[str, str]:
    """Check extension, size and file signature. Returns (extension, mime type)."""
    if not filename:
        raise ResumeFileError("The file has no name.")
    ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_RESUME_EXTENSIONS:
        raise ResumeFileError("Only PDF (.pdf) and Word (.docx) resumes are accepted.")
    size = len(data)
    if size == 0:
        raise ResumeFileError("The file is empty.")
    if size > max_bytes:
        raise ResumeFileError(f"The file is {size / 1_048_576:.1f} MB; the limit is {max_bytes / 1_048_576:.0f} MB.")
    if ext == ".pdf" and not data[:1024].lstrip().startswith(b"%PDF"):
        raise ResumeFileError("This file does not look like a valid PDF.")
    if ext == ".docx":
        if not data.startswith(b"PK"):
            raise ResumeFileError("This file does not look like a valid Word (.docx) document.")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                names = set(archive.namelist())
                if "word/document.xml" not in names:
                    raise ResumeFileError("This file does not look like a valid Word (.docx) document.")
                if any(n.lower().startswith("word/vbaproject") for n in names):
                    raise ResumeFileError("Documents containing macros are not accepted.")
                if sum(i.file_size for i in archive.infolist()) > 50 * 1_048_576:
                    raise ResumeFileError("The document is too large when uncompressed.")
        except zipfile.BadZipFile as exc:
            raise ResumeFileError("This file does not look like a valid Word (.docx) document.") from exc
    return ext, ALLOWED_RESUME_EXTENSIONS[ext]


def _normalise_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace(" ", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()[:MAX_EXTRACTED_TEXT_CHARS]


def _extract_pdf(data: bytes) -> ExtractionResult:
    import pymupdf

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ResumeFileError("The PDF could not be opened. It may be damaged.") from exc
    with doc:
        if doc.needs_pass or doc.is_encrypted:
            raise ResumeFileError("The PDF is password-protected. Upload an unprotected copy.")
        texts, images, multi_col = [], 0, 0
        for page in doc:
            texts.append(page.get_text("text"))
            images += len(page.get_images(full=True))
            # Multi-column heuristic: substantial text blocks starting in both
            # the left and right halves of the page at overlapping heights.
            width = page.rect.width
            blocks = [b for b in page.get_text("blocks") if b[6] == 0 and len(b[4].strip()) > 20]
            left = [b for b in blocks if b[0] < width * 0.30]
            right = [b for b in blocks if b[0] > width * 0.45]
            overlap = any(lb[1] < rb[3] and rb[1] < lb[3] for lb in left for rb in right)
            if len(left) >= 2 and len(right) >= 2 and overlap:
                multi_col += 1
        page_count = doc.page_count
    text = _normalise_text("\n".join(texts))
    result = ExtractionResult(
        text=text, file_type="pdf", page_count=page_count, image_count=images,
        has_text_layer=len(text) >= 50, multi_column_pages=multi_col,
    )
    if not result.has_text_layer:
        result.warnings.append(
            "Little or no text could be extracted. The resume may be a scanned image, which most "
            "applicant tracking systems (ATS) cannot read."
        )
    return result


def _extract_docx(data: bytes) -> ExtractionResult:
    import docx

    try:
        document = docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise ResumeFileError("The Word document could not be opened. It may be damaged.") from exc
    parts = [p.text for p in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            seen: set[int] = set()
            cells = []
            for cell in row.cells:  # merged cells repeat; de-duplicate
                if id(cell._tc) not in seen:
                    seen.add(id(cell._tc))
                    cells.append(cell.text.strip())
            parts.append(" | ".join(c for c in cells if c))
    header_footer = []
    for section in document.sections:
        for part in (section.header, section.footer):
            header_footer.extend(p.text for p in part.paragraphs if p.text.strip())
    images = len(document.inline_shapes)
    text = _normalise_text("\n".join(parts))
    hf_text = _normalise_text("\n".join(header_footer))
    return ExtractionResult(
        text=_normalise_text(text + ("\n" + hf_text if hf_text else "")),
        file_type="docx",
        page_count=0,  # page count is not stored in .docx content
        image_count=images,
        table_count=len(document.tables),
        has_text_layer=len(text) >= 50,
        header_footer_text=hf_text,
    )


def extract_text(filename: str, data: bytes, max_bytes: int = 5 * 1_048_576) -> ExtractionResult:
    """Validate and extract text from a PDF or DOCX resume."""
    ext, _ = validate_resume_file(filename, data, max_bytes)
    return _extract_pdf(data) if ext == ".pdf" else _extract_docx(data)


# ---------------------------------------------------------------------------
# Section, contact and date detection
# ---------------------------------------------------------------------------

SECTION_SYNONYMS: dict[str, tuple[str, ...]] = {
    "summary": ("summary", "professional summary", "profile", "profile summary", "career objective",
                "objective", "about me", "career summary", "professional profile"),
    "education": ("education", "academic details", "academic qualifications", "qualifications",
                  "educational qualifications", "academics", "education details"),
    "skills": ("skills", "technical skills", "key skills", "core skills", "core competencies",
               "skill set", "technologies", "tools and technologies", "technical proficiency", "competencies"),
    "projects": ("projects", "academic projects", "personal projects", "key projects", "project experience",
                 "major projects", "projects undertaken", "selected projects"),
    "experience": ("experience", "work experience", "professional experience", "internships", "internship",
                   "internship experience", "employment history", "work history", "industrial training"),
    "certifications": ("certifications", "certification", "certificates", "courses", "online courses",
                       "trainings", "training and certifications", "licenses and certifications"),
    "achievements": ("achievements", "awards", "accomplishments", "honours", "honors",
                     "awards and achievements", "achievements and awards"),
    "activities": ("extracurricular activities", "extra-curricular activities", "activities",
                   "volunteering", "leadership", "positions of responsibility"),
    "languages": ("languages", "languages known"),
    "personal": ("personal details", "personal information", "personal profile"),
    "declaration": ("declaration",),
}
SECTION_LABELS = {
    "summary": "Professional summary", "education": "Education", "skills": "Technical skills",
    "projects": "Projects", "experience": "Internships / experience", "certifications": "Certifications",
    "achievements": "Achievements", "activities": "Activities / leadership", "languages": "Languages",
    "personal": "Personal details", "declaration": "Declaration",
}
_HEADING_LOOKUP = {syn: key for key, syns in SECTION_SYNONYMS.items() for syn in syns}

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"(?<![\d.])(?:\+\d{1,3}[\s-]?)?(?:\d{5}[\s-]?\d{5}|\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{4})(?![\d.])")
LINKEDIN_RE = re.compile(r"(?:https?://)?(?:[a-z]{2,3}\.)?linkedin\.com/(?:in|pub)/[\w\-%]+/?", re.I)
GITHUB_RE = re.compile(r"(?:https?://)?(?:www\.)?github\.com/[\w\-]+(?:/[\w.\-]+)?/?", re.I)
URL_RE = re.compile(r"(?:https?://|www\.)[\w\-.]+\.[a-z]{2,}(?:/[\w\-./%?=&#]*)?", re.I)


def _heading_key(line: str) -> str | None:
    cleaned = re.sub(r"^[\s•\-*▪●◦■#|]+|[\s:|\-–—]+$", "", line).strip().lower()
    cleaned = re.sub(r"\s+", " ", cleaned).replace("&", "and")
    if not cleaned or len(cleaned) > 45:
        return None
    return _HEADING_LOOKUP.get(cleaned)


@dataclass
class Section:
    key: str
    heading: str
    content: str

    @property
    def word_count(self) -> int:
        return len(re.findall(r"\b\w+\b", self.content))


def detect_sections(text: str) -> dict[str, Section]:
    """Split resume text into known sections using heading detection."""
    sections: dict[str, Section] = {}
    current_key, current_heading, buffer = "_header", "", []
    for line in text.split("\n"):
        key = _heading_key(line)
        if key:
            if current_key != "_header" or buffer:
                _store_section(sections, current_key, current_heading, buffer)
            current_key, current_heading, buffer = key, line.strip(), []
        else:
            buffer.append(line)
    _store_section(sections, current_key, current_heading, buffer)
    return sections


def _store_section(sections: dict[str, Section], key: str, heading: str, lines: list[str]) -> None:
    content = "\n".join(lines).strip()
    if key in sections:  # repeated heading: merge
        sections[key].content = (sections[key].content + "\n" + content).strip()
    else:
        sections[key] = Section(key, heading, content)


def extract_contacts(text: str) -> dict[str, list[str]]:
    linkedin = sorted(set(m.group(0).rstrip("/") for m in LINKEDIN_RE.finditer(text)))
    github = sorted(set(m.group(0).rstrip("/") for m in GITHUB_RE.finditer(text)))
    other_urls = sorted(
        set(u for u in (m.group(0) for m in URL_RE.finditer(text))
            if "linkedin.com" not in u.lower() and "github.com" not in u.lower())
    )
    return {
        "email": sorted(set(EMAIL_RE.findall(text))),
        "phone": sorted(set(m.group(0).strip() for m in PHONE_RE.finditer(text))),
        "linkedin": linkedin,
        "github": github,
        "other_links": other_urls[:5],
    }


MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_DATE = r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s*'?)?(?:19|20)\d{2}"
RANGE_RE = re.compile(
    rf"({_DATE})\s*(?:-|–|—|to|till)\s*({_DATE}|present|current|ongoing|till date|now|date)", re.I
)
YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")


def _parse_date(token: str) -> tuple[int, int] | None:
    token = token.lower().strip()
    year_match = re.search(r"(19|20)\d{2}", token)
    if not year_match:
        return None
    month = next((num for name, num in MONTHS.items() if token.startswith(name)), 1)
    return int(year_match.group(0)), month


def analyse_dates(text: str, graduation_year: int | None = None, today: date | None = None) -> list[str]:
    """Return human-readable date consistency issues (for the trainer to verify)."""
    today = today or date.today()
    issues: list[str] = []
    for match in RANGE_RE.finditer(text):
        start = _parse_date(match.group(1))
        end_token = match.group(2).lower()
        end = None if end_token in {"present", "current", "ongoing", "till date", "now", "date"} else _parse_date(end_token)
        if start and end and end < start:
            issues.append(f"Date range '{match.group(0)}' ends before it starts.")
        if start and start > (today.year, today.month) and not end:
            issues.append(f"'{match.group(0)}' starts in the future but is marked as ongoing.")
    years = [int(y) for y in YEAR_RE.findall(text)]
    future = sorted({y for y in years if y > today.year + 6})
    if future:
        issues.append(f"Unusual future year(s) found: {', '.join(map(str, future))}.")
    if graduation_year and years and graduation_year not in years:
        issues.append(
            f"The graduation year on record ({graduation_year}) does not appear in the resume — "
            "check that the education dates are current."
        )
    return list(dict.fromkeys(issues))


# ---------------------------------------------------------------------------
# Project clarity analysis
# ---------------------------------------------------------------------------

ACTION_VERBS = (
    "analysed", "analyzed", "automated", "built", "cleaned", "collaborated", "configured", "coordinated",
    "created", "deployed", "designed", "developed", "evaluated", "implemented", "improved", "integrated",
    "led", "managed", "migrated", "optimised", "optimized", "organised", "organized", "performed",
    "prepared", "presented", "researched", "resolved", "reduced", "tested", "trained", "visualised",
    "visualized", "wrote", "programmed", "documented", "scraped", "modelled", "modeled", "fine-tuned",
    "containerised", "containerized", "set up", "established", "launched", "supported", "troubleshot",
)
_ACTION_RE = re.compile(r"^\W*(?:" + "|".join(re.escape(v) for v in ACTION_VERBS) + r")\b", re.I | re.M)
_FIRST_PERSON_RE = re.compile(r"\b(?:i|my|me|myself)\b|\bmy role\b|\bresponsible for\b", re.I)
_TEAM_RE = re.compile(r"\b(?:we|our|team|group of)\b", re.I)
_OUTCOME_RE = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|x\b|percent|users|records|rows|students|ms|seconds|hours|minutes|k\b)"
    r"|\b(?:accuracy|reduced|increased|improved|saved|achieved|resulted|outcome|deployed to|used by|f1|precision|recall)\b",
    re.I,
)
_BULLET_RE = re.compile(r"^\s*(?:[•\-*▪●◦■‣–]|\d+[.)])\s*")


@dataclass
class ProjectEntry:
    title: str
    description: str
    word_count: int
    personal_contribution: bool
    team_language_only: bool
    has_outcome: bool

    def issues(self) -> list[str]:
        problems = []
        if self.word_count < 15:
            problems.append("very brief description")
        if self.team_language_only:
            problems.append("describes the team's work without stating the student's own role")
        elif not self.personal_contribution:
            problems.append("personal contribution is not explained")
        if not self.has_outcome:
            problems.append("no result, outcome or measurable impact mentioned")
        return problems


def split_projects(section_text: str) -> list[ProjectEntry]:
    """Split a projects section into entries using title / bullet heuristics."""
    entries: list[tuple[str, list[str]]] = []
    for raw in section_text.split("\n"):
        line = raw.strip()
        if not line:
            continue
        is_bullet = bool(_BULLET_RE.match(line))
        looks_like_title = (not is_bullet and len(line) <= 100 and not line.endswith(".")
                            and len(line.split()) <= 14)
        if looks_like_title or not entries:
            entries.append((_BULLET_RE.sub("", line), []))
        else:
            entries[-1][1].append(_BULLET_RE.sub("", line))
    results = []
    for title, lines in entries:
        description = " ".join(lines)
        full = f"{title} {description}"
        personal = bool(_FIRST_PERSON_RE.search(full) or _ACTION_RE.search("\n".join(lines)))
        team_only = bool(_TEAM_RE.search(full)) and not personal
        results.append(
            ProjectEntry(
                title=title[:100],
                description=description,
                word_count=len(description.split()),
                personal_contribution=personal,
                team_language_only=team_only,
                has_outcome=bool(_OUTCOME_RE.search(full)),
            )
        )
    return results


# ---------------------------------------------------------------------------
# Role alignment (evidence of presence only — never validates skill level)
# ---------------------------------------------------------------------------

ROLE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "AI/ML Engineer": ("python", "machine learning", "deep learning", "tensorflow", "pytorch", "scikit-learn",
                       "nlp", "computer vision", "model", "mlops", "docker", "git", "llm", "data preprocessing"),
    "Data Scientist": ("python", "statistics", "machine learning", "pandas", "numpy", "scikit-learn", "sql",
                       "data visualization", "hypothesis", "regression", "classification", "jupyter", "eda"),
    "Data Analyst": ("excel", "sql", "power bi", "tableau", "dashboard", "pandas", "data cleaning",
                     "statistics", "reporting", "visualization", "python", "kpi", "pivot"),
    "Python Developer": ("python", "django", "flask", "fastapi", "rest api", "sql", "git", "oop",
                         "unit testing", "pytest", "docker", "linux", "postgresql", "mysql"),
    "Software Developer": ("java", "python", "c++", "javascript", "data structures", "algorithms", "git",
                           "oop", "sql", "rest api", "react", "node", "testing", "agile"),
    "IT Support / IT Associate": ("troubleshooting", "windows", "linux", "networking", "hardware", "active directory",
                                  "ticketing", "customer support", "tcp/ip", "office 365", "itil", "helpdesk", "installation"),
    "Other Entry-Level IT Role": ("communication", "teamwork", "excel", "sql", "python", "git", "documentation",
                                  "problem solving", "project", "internship"),
}


def _keyword_pattern(keyword: str) -> re.Pattern:
    variants = {keyword, keyword.replace("visualization", "visualisation"), keyword.replace(" ", "-")}
    return re.compile(r"(?<![\w])(?:" + "|".join(re.escape(v) for v in variants) + r")(?![\w])", re.I)


def role_alignment(text: str, target_role: str) -> dict[str, object]:
    keywords = ROLE_KEYWORDS.get(target_role, ROLE_KEYWORDS["Other Entry-Level IT Role"])
    found = [k for k in keywords if _keyword_pattern(k).search(text)]
    not_found = [k for k in keywords if k not in found]
    ratio = len(found) / len(keywords) if keywords else 0
    level = "strong" if ratio >= 0.5 else "partial" if ratio >= 0.25 else "limited"
    return {
        "target_role": target_role,
        "evidence_found": found,
        "no_evidence_found": not_found,
        "evidence_level": level,
        "note": "Keywords show what the resume mentions, not the student's actual skill level. "
                "Absence means 'no evidence in the resume', not 'lacks the skill'.",
    }


# ---------------------------------------------------------------------------
# Formatting and ATS checks
# ---------------------------------------------------------------------------

_PERSONAL_DETAIL_RE = re.compile(
    r"\b(?:date of birth|d\.o\.b|dob|marital status|religion|caste|father'?s name|mother'?s name|"
    r"gender|nationality|blood group)\b", re.I,
)
_GENERIC_OBJECTIVE_RE = re.compile(
    r"\b(?:challenging (?:position|role|environment)|growth of the organi[sz]ation|"
    r"utili[sz]e my skills|esteemed organi[sz]ation|dynamic organi[sz]ation)\b", re.I,
)
_REPEATED_WORD_RE = re.compile(r"\b([A-Za-z]{2,})\s+\1\b", re.I)
_ICON_RE = re.compile("[-☀-➿\U0001f300-\U0001faff]")


def formatting_checks(text: str, extraction: ExtractionResult) -> list[str]:
    issues: list[str] = []
    words = extraction.word_count
    if words < 200:
        issues.append(f"The resume is very short ({words} words); key details may be missing.")
    elif words > 1000:
        issues.append(f"The resume is long for a fresher ({words} words); aim for one to two pages.")
    if extraction.page_count > 2:
        issues.append(f"The resume is {extraction.page_count} pages; one to two pages is usual for freshers.")
    repeats = sorted({m.group(0) for m in _REPEATED_WORD_RE.finditer(text)
                      if m.group(1).lower() not in {"had", "that", "very"}})
    if repeats:
        issues.append("Possible repeated words: " + ", ".join(f"'{r}'" for r in repeats[:5]) + ".")
    bullets = {m.group(0).strip()[0] for line in text.split("\n") if (m := _BULLET_RE.match(line)) and m.group(0).strip()}
    bullets = {b for b in bullets if not b.isdigit()}
    if len(bullets) > 2:
        issues.append("Several different bullet symbols are used; use one consistent style.")
    lines = [ln for ln in text.split("\n") if len(ln.strip()) > 25]
    caps = [ln for ln in lines if ln.isupper()]
    if lines and len(caps) / len(lines) > 0.25:
        issues.append("Many long lines are in capital letters, which reduces readability.")
    if _PERSONAL_DETAIL_RE.search(text):
        issues.append(
            "Personal details (such as date of birth, marital status, religion or parents' names) are "
            "not needed on a resume and can be removed."
        )
    if _GENERIC_OBJECTIVE_RE.search(text):
        issues.append("The objective/summary uses generic phrases; make it specific to the target role.")
    if re.search(r"references? (?:are )?available (?:up)?on request", text, re.I):
        issues.append("'References available on request' can be removed to save space.")
    return issues


def ats_checks(extraction: ExtractionResult, sections: dict[str, Section], contacts: dict[str, list[str]]) -> list[str]:
    issues = list(extraction.warnings)
    if extraction.multi_column_pages:
        issues.append("Multi-column layout detected; some ATS read columns out of order. A single-column layout is safer.")
    if extraction.table_count:
        issues.append(f"{extraction.table_count} table(s) found; some ATS skip text inside tables.")
    if extraction.image_count:
        issues.append(f"{extraction.image_count} image(s) or icon(s) found; ATS cannot read text inside images. A photo is not required.")
    if extraction.header_footer_text and (
        EMAIL_RE.search(extraction.header_footer_text) or PHONE_RE.search(extraction.header_footer_text)
    ):
        issues.append("Contact details are in the page header/footer, which some ATS ignore. Move them into the main body.")
    if _ICON_RE.search(extraction.text):
        issues.append("Special symbols or icons are used; replace them with plain text labels (e.g. 'Email:').")
    standard = {"education", "skills", "projects", "experience"}
    missing_headings = [SECTION_LABELS[k] for k in sorted(standard) if k not in sections]
    if extraction.has_text_layer and len(missing_headings) >= 2:
        issues.append("Standard headings were not detected for: " + ", ".join(missing_headings)
                      + ". Use common headings so ATS can find each section.")
    if not contacts["email"]:
        issues.append("No email address could be read from the resume text.")
    return issues


# ---------------------------------------------------------------------------
# Checklist assembly
# ---------------------------------------------------------------------------

ChecklistStatus = Literal["present", "partial", "missing", "review"]
STATUS_LABELS = {"present": "Present", "partial": "Needs work", "missing": "Not found", "review": "Trainer to verify"}


@dataclass
class ChecklistItem:
    key: str
    label: str
    status: ChecklistStatus
    detail: str


@dataclass
class RuleBasedReview:
    target_role: str
    word_count: int
    page_count: int
    sections_found: list[str]
    contacts: dict[str, list[str]]
    checklist: list[ChecklistItem]
    projects: list[ProjectEntry]
    role_alignment: dict[str, object]
    date_issues: list[str]
    formatting_issues: list[str]
    ats_issues: list[str]
    suggested_improvements: list[str]
    suggested_questions: list[str]

    def to_dict(self) -> dict:
        data = asdict(self)
        data["projects"] = [dict(asdict(p), issues=p.issues()) for p in self.projects]
        return data


def _section_status(sections: dict[str, Section], key: str, min_words: int) -> tuple[ChecklistStatus, str]:
    section = sections.get(key)
    if section is None:
        return "missing", "No section heading found."
    if section.word_count < min_words:
        return "partial", f"Section found but brief ({section.word_count} words)."
    return "present", f"Section found ({section.word_count} words)."


def analyse_resume(
    extraction: ExtractionResult, target_role: str, graduation_year: int | None = None, today: date | None = None
) -> RuleBasedReview:
    """Run every rule-based check and build the 13-point screening checklist."""
    text = extraction.text
    sections = detect_sections(text)
    contacts = extract_contacts(text)
    projects = split_projects(sections["projects"].content) if "projects" in sections else []
    alignment = role_alignment(text, target_role)
    date_issues = analyse_dates(text, graduation_year, today)
    formatting = formatting_checks(text, extraction)
    ats = ats_checks(extraction, sections, contacts)

    checklist: list[ChecklistItem] = []

    contact_bits = [n for n, k in (("email", "email"), ("phone", "phone")) if contacts[k]]
    checklist.append(ChecklistItem(
        "contact", "Contact information",
        "present" if len(contact_bits) == 2 else "partial" if contact_bits else "missing",
        "Found: " + ", ".join(contact_bits) if contact_bits else "No email or phone number detected.",
    ))
    for key, label, min_words in (
        ("summary", "Professional summary", 15),
        ("education", "Education", 8),
        ("skills", "Technical skills (presence and presentation only)", 5),
    ):
        status, detail = _section_status(sections, key, min_words)
        if key == "summary" and status == "present" and _GENERIC_OBJECTIVE_RE.search(sections[key].content):
            status, detail = "partial", "Summary found but uses generic phrases."
        checklist.append(ChecklistItem(key, label, status, detail))

    if not projects:
        checklist.append(ChecklistItem("projects", "Projects", "missing", "No projects section found."))
    else:
        unclear = [p for p in projects if p.issues()]
        checklist.append(ChecklistItem(
            "projects", "Projects",
            "present" if not unclear else "partial",
            f"{len(projects)} project(s) found; {len(unclear)} need clearer contribution or outcome."
            if unclear else f"{len(projects)} project(s) found with contribution and outcome described.",
        ))
    for key, label, min_words in (
        ("experience", "Internships / experience", 10),
        ("certifications", "Certifications", 3),
        ("achievements", "Achievements", 3),
    ):
        status, detail = _section_status(sections, key, min_words)
        if status == "missing" and key in {"experience", "certifications", "achievements"}:
            detail += " Optional for freshers — check whether the student has any to add."
        checklist.append(ChecklistItem(key, label, status, detail))

    checklist.append(ChecklistItem(
        "github", "GitHub profile", "present" if contacts["github"] else "missing",
        contacts["github"][0] if contacts["github"] else "No GitHub link found (recommended for technical roles).",
    ))
    checklist.append(ChecklistItem(
        "linkedin", "LinkedIn profile", "present" if contacts["linkedin"] else "missing",
        contacts["linkedin"][0] if contacts["linkedin"] else "No LinkedIn link found.",
    ))
    checklist.append(ChecklistItem(
        "formatting", "Grammar and formatting (basic checks)",
        "present" if not formatting else "partial",
        "No basic formatting issues detected (not a full grammar check)."
        if not formatting else f"{len(formatting)} formatting point(s) to review.",
    ))
    checklist.append(ChecklistItem(
        "dates", "Consistency of dates and information",
        "present" if not date_issues else "review",
        "No date inconsistencies detected." if not date_issues else f"{len(date_issues)} point(s) to verify.",
    ))
    checklist.append(ChecklistItem(
        "role_alignment", "Target-role alignment",
        {"strong": "present", "partial": "partial", "limited": "review"}[alignment["evidence_level"]],
        f"Resume mentions {len(alignment['evidence_found'])} of {len(alignment['evidence_found']) + len(alignment['no_evidence_found'])} "
        f"common {target_role} keywords (evidence of presence only).",
    ))

    improvements, questions = _rule_based_suggestions(sections, contacts, projects, alignment, formatting, ats, date_issues)
    return RuleBasedReview(
        target_role=target_role,
        word_count=extraction.word_count,
        page_count=extraction.page_count,
        sections_found=[SECTION_LABELS.get(k, k) for k in sections if k != "_header"],
        contacts=contacts,
        checklist=checklist,
        projects=projects,
        role_alignment=alignment,
        date_issues=date_issues,
        formatting_issues=formatting,
        ats_issues=ats,
        suggested_improvements=improvements,
        suggested_questions=questions,
    )


def _rule_based_suggestions(sections, contacts, projects, alignment, formatting, ats, date_issues):
    improvements: list[str] = []
    questions: list[str] = []
    if "summary" not in sections:
        improvements.append("Add a 2–3 line professional summary naming the target role and your strongest relevant evidence.")
    for p in projects:
        problems = p.issues()
        if not problems:
            continue
        if "personal contribution is not explained" in problems or any("own role" in x for x in problems):
            improvements.append(f"Project '{p.title}': start bullets with what YOU did (e.g. 'Built…', 'Cleaned…').")
            questions.append(f"In '{p.title}', what exactly did you build or decide yourself?")
        if "no result, outcome or measurable impact mentioned" in problems:
            improvements.append(f"Project '{p.title}': add the result or impact (accuracy, time saved, users, insight found).")
            questions.append(f"What was the outcome of '{p.title}', and how did you measure it?")
        if "very brief description" in problems:
            improvements.append(f"Project '{p.title}': add one or two lines on the problem, tools and result.")
    if not contacts["github"] and alignment["target_role"] != "IT Support / IT Associate":
        improvements.append("Add a GitHub link with your best projects pinned and README files explaining them.")
    if not contacts["linkedin"]:
        improvements.append("Add a LinkedIn profile link that matches the resume.")
    if "experience" in sections:
        questions.append("Tell me about your internship: what were your responsibilities and what did you deliver?")
    if "certifications" in sections:
        questions.append("Which certification was most useful, and how have you applied what you learned?")
    if alignment["evidence_level"] != "strong":
        improvements.append(
            f"If you have relevant experience for {alignment['target_role']} that is not on the resume, add it with an example "
            "(the resume currently shows limited evidence for this role)."
        )
    improvements.extend(formatting)
    improvements.extend(a for a in ats if a not in improvements)
    for issue in date_issues:
        questions.append(f"Please clarify: {issue}")
    questions.append("Why is this target role the right next step for you, based on your resume?")
    return list(dict.fromkeys(improvements)), list(dict.fromkeys(questions))[:10]


# ---------------------------------------------------------------------------
# AI-assisted review
# ---------------------------------------------------------------------------


class EvidencePoint(BaseModel):
    point: str = Field(description="A specific strength of the resume")
    resume_quote: str = Field(default="", description="Short exact quote (max 20 words) copied from the resume that supports the point")


class GapPoint(BaseModel):
    point: str
    gap_type: Literal["missing_evidence", "unclear", "formatting", "consistency"] = "missing_evidence"


class VerificationArea(BaseModel):
    item: str = Field(description="Resume claim the trainer should verify in the interview")
    reason: str
    suggested_question: str


class AIResumeReview(BaseModel):
    strengths: list[EvidencePoint] = Field(default_factory=list)
    gaps: list[GapPoint] = Field(default_factory=list)
    verification_areas: list[VerificationArea] = Field(default_factory=list)
    improvements: list[str] = Field(default_factory=list)
    interview_questions: list[str] = Field(default_factory=list)
    project_clarity_notes: list[str] = Field(default_factory=list)
    role_alignment_summary: str = ""


RESUME_TASK = """
Review the resume below for an entry-level {role} applicant (a fresher or final-year student).
Assess ONLY resume quality and credibility: structure, readability, missing or unclear information,
clarity of project descriptions, whether personal contributions are explained, role alignment based on
evidence in the resume, ATS readability, grammar and formatting.
Do NOT test or rate technical skill depth; do NOT score the resume; do NOT judge employability.

Return:
- strengths: up to 6, each with resume_quote = a short EXACT quote copied from the resume.
- gaps: up to 8. Use gap_type 'missing_evidence' when something is not shown (not that the student lacks it).
- verification_areas: up to 6 claims the trainer should verify, with a neutral question for each.
- improvements: up to 8 concrete, actionable suggestions.
- interview_questions: 5–8 questions based on the resume content.
- project_clarity_notes: one note per project on clarity of problem, personal contribution and outcome.
- role_alignment_summary: 2–3 sentences on evidence of alignment with the {role} role.
Rule-based findings are provided for context; you may confirm or add to them but never contradict facts in the resume.
""".strip()


def _normalise_for_match(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def quote_found(quote: str, source: str, threshold: float = 0.8) -> bool:
    """True if a quote (or ≥80% of its words, in order-insensitive form) occurs in the source."""
    q = _normalise_for_match(quote)
    if not q:
        return False
    s = _normalise_for_match(source)
    if q in s:
        return True
    q_words = q.split()
    s_words = set(s.split())
    return len(q_words) >= 3 and sum(w in s_words for w in q_words) / len(q_words) >= threshold


def verify_ai_review(review: AIResumeReview, resume_text: str) -> tuple[AIResumeReview, list[str]]:
    """Flag AI strengths whose supporting quote cannot be found in the resume."""
    warnings: list[str] = []
    checked: list[EvidencePoint] = []
    for strength in review.strengths[:6]:
        if not quote_found(strength.resume_quote, resume_text):
            warnings.append(f"Unverified strength (quote not found in resume): {strength.point}")
            strength = EvidencePoint(point=f"{strength.point} [VERIFY — supporting quote not found in resume]",
                                     resume_quote=strength.resume_quote)
        checked.append(strength)
    review.strengths = checked
    review.gaps = review.gaps[:8]
    review.verification_areas = review.verification_areas[:6]
    review.improvements = review.improvements[:8]
    review.interview_questions = review.interview_questions[:8]
    return review, warnings


def ai_review_resume(
    client: AIClient, resume_text: str, rule_review: RuleBasedReview, candidate_name: str | None = None
) -> tuple[AIResumeReview, list[str]]:
    """Ask the AI for a draft review; returns (review, verification warnings)."""
    limit = getattr(client, "max_input_chars", 15000)  # smaller for providers with low per-minute limits
    redacted = redact_pii(resume_text, [candidate_name] if candidate_name else None)[:limit]
    context = {
        "target_role": rule_review.target_role,
        "sections_found": rule_review.sections_found,
        "project_issues": {p.title: p.issues() for p in rule_review.projects},
        "ats_issues": rule_review.ats_issues,
        "date_issues": rule_review.date_issues,
        "formatting_issues": rule_review.formatting_issues,
    }
    payload = f"RULE-BASED FINDINGS:\n{json.dumps(context, ensure_ascii=False)}\n\nRESUME TEXT:\n{redacted}"
    review = client.generate(
        task=RESUME_TASK.format(role=rule_review.target_role), payload=payload, output_model=AIResumeReview
    )
    # Quotes are checked against the redacted text the AI actually saw.
    return verify_ai_review(review, redacted)


def build_editable_review(rule_review: RuleBasedReview, ai_review: AIResumeReview | None) -> dict[str, list[str] | str]:
    """Combine rule-based and AI suggestions into the fields the trainer edits."""
    strengths: list[str] = []
    gaps: list[str] = []
    verification: list[str] = []
    improvements = list(rule_review.suggested_improvements)
    questions = list(rule_review.suggested_questions)
    summary = ""
    for item in rule_review.checklist:
        if item.status == "present" and item.key in {"projects", "experience", "skills", "education", "summary"}:
            strengths.append(f"{item.label}: {item.detail}")
        elif item.status == "missing":
            gaps.append(f"{item.label}: {item.detail}")
        elif item.status in {"partial", "review"}:
            gaps.append(f"{item.label}: {item.detail}")
    verification.extend(rule_review.date_issues)
    if ai_review:
        strengths = [s.point + (f' — "{s.resume_quote}"' if s.resume_quote else "") for s in ai_review.strengths] or strengths
        gaps = list(dict.fromkeys(gaps + [g.point for g in ai_review.gaps]))
        verification = list(dict.fromkeys(
            verification + [f"{v.item} — {v.reason} (Ask: {v.suggested_question})" for v in ai_review.verification_areas]))
        improvements = list(dict.fromkeys(ai_review.improvements + improvements))
        questions = list(dict.fromkeys(ai_review.interview_questions + questions))
        summary = ai_review.role_alignment_summary
    if not summary:
        align = rule_review.role_alignment
        summary = (
            f"The resume mentions {', '.join(align['evidence_found']) or 'few'} relevant to {rule_review.target_role}. "
            "This shows evidence of presence only; skill level is assessed separately."
        )
    return {
        "strengths": strengths[:10],
        "gaps": gaps[:12],
        "verification_areas": verification[:10],
        "improvements": improvements[:12],
        "interview_questions": questions[:10],
        "role_alignment_summary": summary,
        "trainer_notes": "",
    }
