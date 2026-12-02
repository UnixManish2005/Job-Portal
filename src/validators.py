"""Input validation and sanitisation shared by forms and services."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Any

from src.constants import TARGET_ROLES

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 ()-]{6,19}$")


class ValidationError(ValueError):
    """Raised with a list of user-friendly messages."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def clean_text(value: Any, max_len: int | None = None) -> str:
    """Strip, normalise unicode and remove control characters (keeps newlines/tabs)."""
    if value is None:
        return ""
    text = unicodedata.normalize("NFC", str(value))
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    text = text.strip()
    if max_len is not None and len(text) > max_len:
        text = text[:max_len].rstrip()
    return text


def optional_text(value: Any, max_len: int | None = None) -> str | None:
    text = clean_text(value, max_len)
    return text or None


@dataclass
class StudentInput:
    full_name: str
    email: str
    phone: str | None
    college: str
    course: str
    graduation_year: int
    target_role: str
    consent_recorded: bool
    notes: str | None = None

    def to_record(self) -> dict[str, Any]:
        record = {
            "full_name": self.full_name,
            "email": self.email,
            "phone": self.phone,
            "college": self.college,
            "course": self.course,
            "graduation_year": self.graduation_year,
            "target_role": self.target_role,
            "consent_recorded": self.consent_recorded,
            "notes": self.notes,
        }
        if self.consent_recorded:
            record["consent_date"] = date.today().isoformat()
        return record


def validate_student(data: dict[str, Any], *, today: date | None = None) -> StudentInput:
    """Validate a student form. Raises ValidationError listing every problem."""
    today = today or date.today()
    errors: list[str] = []

    full_name = clean_text(data.get("full_name"))
    if not 2 <= len(full_name) <= 120:
        errors.append("Full name must be between 2 and 120 characters.")

    email = clean_text(data.get("email")).lower()
    if not EMAIL_RE.match(email) or len(email) > 254:
        errors.append("Enter a valid email address.")

    phone = optional_text(data.get("phone"))
    if phone and not PHONE_RE.match(phone):
        errors.append("Contact number may contain digits, spaces, brackets, '-' and a leading '+' (7–20 characters).")

    college = clean_text(data.get("college"))
    if not 2 <= len(college) <= 200:
        errors.append("College/institute must be between 2 and 200 characters.")

    course = clean_text(data.get("course"))
    if not 2 <= len(course) <= 120:
        errors.append("Degree/course must be between 2 and 120 characters.")

    year_raw = data.get("graduation_year")
    try:
        graduation_year = int(year_raw)
    except (TypeError, ValueError):
        graduation_year = 0
    if not today.year - 10 <= graduation_year <= today.year + 6:
        errors.append(f"Graduation year must be between {today.year - 10} and {today.year + 6}.")

    target_role = clean_text(data.get("target_role"))
    if target_role not in TARGET_ROLES:
        errors.append("Select a valid target job role.")

    consent = bool(data.get("consent_recorded"))
    if data.get("require_consent", True) and not consent:
        errors.append("Confirm that the student has consented to their data being stored for training.")

    notes = optional_text(data.get("notes"), 1000)

    if errors:
        raise ValidationError(errors)
    return StudentInput(full_name, email, phone, college, course, graduation_year, target_role, consent, notes)


def safe_filename(name: str, max_len: int = 120) -> str:
    """Return a display-safe file name (the storage path never uses it)."""
    base = clean_text(name).replace("\\", "/").split("/")[-1]
    base = re.sub(r"[^\w.\- ()]", "_", base)
    return (base or "resume")[:max_len]
