"""Student and resume data access (Supabase, RLS-protected)."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from config.settings import get_settings
from src.constants import RESUME_BUCKET
from src.database import DatabaseError, execute, get_client, run
from src.resume_analyzer import ExtractionResult, extract_text
from src.validators import StudentInput, clean_text, safe_filename

logger = logging.getLogger(__name__)

STUDENT_COLUMNS = (
    "student_id, student_code, full_name, email, phone, college, course, graduation_year, "
    "target_role, consent_recorded, consent_date, notes, created_at, updated_at"
)


# ---------------------------------------------------------------------------
# Students
# ---------------------------------------------------------------------------


def list_students(search: str = "", target_role: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    query = get_client().table("students").select(STUDENT_COLUMNS).order("created_at", desc=True).limit(limit)
    if target_role:
        query = query.eq("target_role", target_role)
    term = clean_text(search, 80)
    if term:
        # Strip characters that have meaning in PostgREST filter syntax.
        safe = "".join(ch for ch in term if ch.isalnum() or ch in " @.-_")
        if safe:
            query = query.or_(f"full_name.ilike.%{safe}%,email.ilike.%{safe}%,student_code.ilike.%{safe}%,college.ilike.%{safe}%")
    return execute("load students", query)


def get_student(student_id: str) -> dict[str, Any] | None:
    rows = execute("load the student", get_client().table("students").select(STUDENT_COLUMNS).eq("student_id", student_id).limit(1))
    return rows[0] if rows else None


def create_student(data: StudentInput, trainer_id: str) -> dict[str, Any]:
    record = data.to_record() | {"created_by": trainer_id}
    rows = execute("add the student", get_client().table("students").insert(record))
    if not rows:
        raise DatabaseError("The student could not be saved.")
    return rows[0]


def update_student(student_id: str, data: StudentInput, keep_consent_date: str | None = None) -> dict[str, Any]:
    record = data.to_record()
    if data.consent_recorded and keep_consent_date:
        record["consent_date"] = keep_consent_date
    if not data.consent_recorded:
        record["consent_date"] = None
    rows = execute("update the student", get_client().table("students").update(record).eq("student_id", student_id))
    if not rows:
        raise DatabaseError("The student could not be updated (it may have been deleted).")
    return rows[0]


def delete_student(student_id: str) -> None:
    """Delete a student, their resume files and (by cascade) all related records."""
    resumes = list_resumes(student_id)
    paths = [r["storage_path"] for r in resumes]
    if paths:
        run("delete resume files", lambda: get_client().storage.from_(RESUME_BUCKET).remove(paths))
    execute("delete the student", get_client().table("students").delete().eq("student_id", student_id))


# ---------------------------------------------------------------------------
# Resumes
# ---------------------------------------------------------------------------

RESUME_COLUMNS = "resume_id, student_id, file_name, storage_path, mime_type, file_size_bytes, page_count, uploaded_at"


def list_resumes(student_id: str) -> list[dict[str, Any]]:
    return execute(
        "load resumes",
        get_client().table("resumes").select(RESUME_COLUMNS).eq("student_id", student_id).order("uploaded_at", desc=True),
    )


def get_resume(resume_id: str, include_text: bool = True) -> dict[str, Any] | None:
    columns = RESUME_COLUMNS + (", extracted_text" if include_text else "")
    rows = execute("load the resume", get_client().table("resumes").select(columns).eq("resume_id", resume_id).limit(1))
    return rows[0] if rows else None


def upload_resume(student_id: str, filename: str, data: bytes, trainer_id: str) -> tuple[dict[str, Any], ExtractionResult]:
    """Validate, extract text, store the file privately and record metadata.

    The storage path uses a random UUID (never the original file name). If the
    metadata insert fails, the uploaded file is removed again.
    """
    settings = get_settings()
    extraction = extract_text(filename, data, settings.max_upload_bytes)  # raises ResumeFileError
    ext = filename.rsplit(".", 1)[-1].lower()
    mime = ("application/pdf" if ext == "pdf"
            else "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
    path = f"{student_id}/{uuid.uuid4()}.{ext}"
    bucket = get_client().storage.from_(RESUME_BUCKET)
    run("upload the resume file", lambda: bucket.upload(path, data, {"content-type": mime, "upsert": "false"}))
    record = {
        "student_id": student_id,
        "file_name": safe_filename(filename),
        "storage_path": path,
        "mime_type": mime,
        "file_size_bytes": len(data),
        "page_count": extraction.page_count or None,
        "extracted_text": extraction.text,
        "uploaded_by": trainer_id,
    }
    try:
        rows = execute("save resume details", get_client().table("resumes").insert(record))
    except DatabaseError:
        try:
            bucket.remove([path])
        except Exception as exc:  # best effort clean-up
            logger.warning("Could not remove orphaned resume file %s: %s", path, exc)
        raise
    return rows[0], extraction


def download_resume(storage_path: str) -> bytes:
    return run("download the resume", lambda: get_client().storage.from_(RESUME_BUCKET).download(storage_path))


def delete_resume(resume: dict[str, Any]) -> None:
    run("delete the resume file", lambda: get_client().storage.from_(RESUME_BUCKET).remove([resume["storage_path"]]))
    execute("delete resume details", get_client().table("resumes").delete().eq("resume_id", resume["resume_id"]))


# ---------------------------------------------------------------------------
# Resume reviews
# ---------------------------------------------------------------------------


def list_resume_reviews(student_id: str) -> list[dict[str, Any]]:
    return execute(
        "load resume reviews",
        get_client().table("resume_reviews")
        .select("review_id, resume_id, student_id, target_role, status, ai_model, final_review, checklist, approved_at, created_at, updated_at")
        .eq("student_id", student_id)
        .order("created_at", desc=True),
    )


def get_resume_review(review_id: str) -> dict[str, Any] | None:
    rows = execute("load the resume review",
                   get_client().table("resume_reviews").select("*").eq("review_id", review_id).limit(1))
    return rows[0] if rows else None


def save_resume_review(
    *,
    review_id: str | None,
    resume_id: str,
    student_id: str,
    target_role: str,
    checklist: list[dict],
    ai_draft: dict | None,
    ai_model: str | None,
    final_review: dict,
    approve: bool,
    trainer_id: str,
) -> dict[str, Any]:
    from datetime import datetime, timezone

    record = {
        "resume_id": resume_id,
        "student_id": student_id,
        "target_role": target_role,
        "checklist": checklist,
        "ai_draft": ai_draft,
        "ai_model": ai_model,
        "final_review": final_review,
        "status": "approved" if approve else "draft",
        "reviewed_by": trainer_id,
        "approved_at": datetime.now(timezone.utc).isoformat() if approve else None,
    }
    table = get_client().table("resume_reviews")
    if review_id:
        rows = execute("update the resume review", table.update(record).eq("review_id", review_id))
    else:
        rows = execute("save the resume review", table.insert(record))
    if not rows:
        raise DatabaseError("The resume review could not be saved.")
    return rows[0]
