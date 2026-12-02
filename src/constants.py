"""Application-wide constants shared by services, UI and tests."""

from __future__ import annotations

APP_NAME = "Student Job Readiness Assessment Portal"

# Must match the CHECK constraints in supabase/schema.sql
# (verified by tests/test_seed_consistency.py).
TARGET_ROLES: tuple[str, ...] = (
    "AI/ML Engineer",
    "Data Scientist",
    "Data Analyst",
    "Python Developer",
    "Software Developer",
    "IT Support / IT Associate",
    "Other Entry-Level IT Role",
)

RESUME_BUCKET = "resumes"
ALLOWED_RESUME_EXTENSIONS: dict[str, str] = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
DEFAULT_MAX_UPLOAD_MB = 5
MAX_EXTRACTED_TEXT_CHARS = 100_000

PRIORITIES: tuple[str, ...] = ("high", "medium", "low")
ACTION_STATUSES: tuple[str, ...] = ("pending", "in_progress", "completed")
ACTION_STATUS_LABELS = {"pending": "Pending", "in_progress": "In progress", "completed": "Completed"}

TECHNICAL_SEPARATION_NOTE = (
    "The final score is this HR interview score (out of 100) plus the 15 ML/DL questions (1 mark each), "
    "out of 115. Coding tests and other technical assessments are not included."
)

# Text length limits (mirrored in the database CHECK constraints).
MAX_NOTE_CHARS = 3000
MAX_OVERALL_NOTES_CHARS = 5000
