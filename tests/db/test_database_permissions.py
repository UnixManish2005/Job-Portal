"""Database permission and integrity tests (Row Level Security + create_assessment).

These run against a LOCAL PostgreSQL server (never your Supabase project).
They are skipped unless TEST_DATABASE_URL points at a server where the test
user may create databases, e.g.

    TEST_DATABASE_URL=postgresql://postgres@localhost:5432/postgres pytest tests/db -v

A throw-away database 'jrp_permissions_test' is created and dropped.
Supabase's auth/storage schemas and roles are stubbed by supabase_stub.sql.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")

ADMIN_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="TEST_DATABASE_URL not set")

ROOT = Path(__file__).resolve().parents[2]
SQL_FILES = [
    ROOT / "tests" / "db" / "supabase_stub.sql",
    ROOT / "supabase" / "schema.sql",
    ROOT / "supabase" / "policies.sql",
    ROOT / "supabase" / "storage.sql",
    ROOT / "supabase" / "seed.sql",
    ROOT / "supabase" / "upgrade_ml_dl_quiz.sql",  # must be harmless on a fresh install
]
TEST_DB = "jrp_permissions_test"
TRAINER_UID = "11111111-1111-4111-8111-111111111111"
TRAINER2_UID = "33333333-3333-4333-8333-333333333333"
INTRUDER_UID = "22222222-2222-4222-8222-222222222222"
INACTIVE_UID = "44444444-4444-4444-8444-444444444444"
CRITERIA = {
    "resume_quality": 15, "self_introduction": 10, "communication": 15, "behavioural": 20,
    "situational": 15, "professionalism": 10, "career_clarity": 10, "etiquette": 5,
}


def _db_url(dbname: str) -> str:
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    params = conninfo_to_dict(ADMIN_URL)
    params["dbname"] = dbname
    return make_conninfo(**params)


@pytest.fixture(scope="module")
def db():
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f"drop database if exists {TEST_DB} with (force)")
        admin.execute(f"create database {TEST_DB}")
    conn = psycopg.connect(_db_url(TEST_DB), autocommit=True)
    for path in SQL_FILES:
        conn.execute(path.read_text(encoding="utf-8"))
    conn.execute(
        "insert into auth.users (id, email) values (%s, 't1@example.com'), (%s, 't2@example.com'), "
        "(%s, 'intruder@example.com'), (%s, 'inactive@example.com')",
        (TRAINER_UID, TRAINER2_UID, INTRUDER_UID, INACTIVE_UID),
    )
    conn.execute(
        "insert into public.trainers (auth_user_id, full_name, email, is_active) values "
        "(%s, 'Trainer One', 't1@example.com', true), (%s, 'Trainer Two', 't2@example.com', true), "
        "(%s, 'Former Trainer', 'inactive@example.com', false)",
        (TRAINER_UID, TRAINER2_UID, INACTIVE_UID),
    )
    conn.execute(
        "insert into public.students (student_id, full_name, email, college, course, graduation_year, "
        "target_role) values ('aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'Test Student', 'test@example.com', "
        "'Test College', 'MCA', 2026, 'Data Analyst')"
    )
    yield conn
    conn.close()
    with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
        admin.execute(f"drop database if exists {TEST_DB} with (force)")


STUDENT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


@contextmanager
def as_user(conn, role: str, uid: str | None = None):
    """Run statements as a Supabase role inside a transaction that is rolled back."""
    with conn.transaction(force_rollback=True):
        conn.execute(f"set local role {role}")
        conn.execute("select set_config('request.jwt.claim.sub', %s, true)", (uid or "",))
        yield conn


def payload(**overrides) -> str:
    scores = overrides.pop("scores", None) or [
        {"criterion_key": k, "score": v, "observation": "obs", "candidate_evidence": "ev"}
        for k, v in {"resume_quality": 12, "self_introduction": 8, "communication": 12, "behavioural": 16,
                     "situational": 12, "professionalism": 8, "career_clarity": 8, "etiquette": 4}.items()
    ]
    body = {
        "student_id": STUDENT_ID,
        "target_role": "Data Analyst",
        "scores": scores,
        "answers": [{"question_category": "introduction", "question_text": "Tell me about yourself.",
                     "candidate_response_notes": "notes", "star_elements": ["situation", "result"]}],
    }
    body.update(overrides)
    return json.dumps(body)


def test_anon_cannot_read_students(db):
    with as_user(db, "anon"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("select * from public.students").fetchall()


def test_non_trainer_sees_nothing_and_cannot_insert(db):
    with as_user(db, "authenticated", INTRUDER_UID):
        assert db.execute("select count(*) from public.students").fetchone()[0] == 0
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute(
                "insert into public.students (full_name, email, college, course, graduation_year, target_role) "
                "values ('X Y', 'x@example.com', 'Demo College', 'MCA', 2026, 'Data Analyst')"
            )


def test_inactive_trainer_has_no_access(db):
    with as_user(db, "authenticated", INACTIVE_UID):
        assert db.execute("select count(*) from public.students").fetchone()[0] == 0
        assert db.execute("select public.is_trainer()").fetchone()[0] is False


def test_trainer_can_create_and_read_students(db):
    with as_user(db, "authenticated", TRAINER_UID):
        code = db.execute(
            "insert into public.students (full_name, email, college, course, graduation_year, target_role) "
            "values ('New Student', 'new@example.com', 'Demo College', 'BCA', 2027, 'Python Developer') returning student_code"
        ).fetchone()[0]
        assert code.startswith("STU-")
        assert db.execute("select count(*) from public.students").fetchone()[0] == 2


def test_student_validation_constraints(db):
    with as_user(db, "authenticated", TRAINER_UID):
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute(
                "insert into public.students (full_name, email, college, course, graduation_year, target_role) "
                "values ('Bad Role', 'bad@example.com', 'Demo College', 'BCA', 2027, 'Astronaut')"
            )


def test_create_assessment_calculates_total_server_side(db):
    with as_user(db, "authenticated", TRAINER_UID):
        aid = db.execute("select public.create_assessment(%s::jsonb)", (payload(),)).fetchone()[0]
        row = db.execute(
            "select total_score, readiness_category, attempt_number from public.assessments where assessment_id = %s",
            (aid,),
        ).fetchone()
        assert row == (80, "B", 1)
        assert db.execute(
            "select count(*) from public.assessment_evidence where assessment_id = %s", (aid,)
        ).fetchone()[0] == 8
        star = db.execute(
            "select star_elements from public.assessment_answers where assessment_id = %s", (aid,)
        ).fetchone()[0]
        assert star == ["situation", "result"]
        aid2 = db.execute("select public.create_assessment(%s::jsonb)", (payload(),)).fetchone()[0]
        assert db.execute(
            "select attempt_number from public.assessments where assessment_id = %s", (aid2,)
        ).fetchone()[0] == 2


def test_client_supplied_total_is_ignored(db):
    with as_user(db, "authenticated", TRAINER_UID):
        aid = db.execute(
            "select public.create_assessment(%s::jsonb)",
            (payload(total_score=100, readiness_category="A"),),
        ).fetchone()[0]
        assert db.execute(
            "select total_score, readiness_category from public.assessments where assessment_id = %s", (aid,)
        ).fetchone() == (80, "B")


@pytest.mark.parametrize(
    "bad_scores, message",
    [
        ({"etiquette": 6}, "between 0 and 5"),
        ({"etiquette": -1}, "between 0 and 5"),
        ({"etiquette": 3.5}, "whole number"),
    ],
)
def test_create_assessment_rejects_invalid_scores(db, bad_scores, message):
    scores = [{"criterion_key": k, "score": bad_scores.get(k, v)} for k, v in CRITERIA.items()]
    with as_user(db, "authenticated", TRAINER_UID):
        with pytest.raises(psycopg.errors.InvalidParameterValue, match=message):
            db.execute("select public.create_assessment(%s::jsonb)", (payload(scores=scores),))


def test_create_assessment_requires_every_criterion_once(db):
    missing = [{"criterion_key": k, "score": 1} for k in list(CRITERIA)[:-1]]
    duplicated = missing + [{"criterion_key": "resume_quality", "score": 1}]
    with as_user(db, "authenticated", TRAINER_UID):
        for scores in (missing, duplicated):
            with db.transaction(force_rollback=True):
                with pytest.raises(psycopg.errors.InvalidParameterValue, match="exactly once"):
                    db.execute("select public.create_assessment(%s::jsonb)", (payload(scores=scores),))


def test_non_trainer_cannot_create_assessment(db):
    with as_user(db, "authenticated", INTRUDER_UID):
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="Not authorised"):
            db.execute("select public.create_assessment(%s::jsonb)", (payload(),))


def test_assessments_are_immutable_for_trainers(db):
    with as_user(db, "authenticated", TRAINER_UID):
        aid = db.execute("select public.create_assessment(%s::jsonb)", (payload(),)).fetchone()[0]
        for stmt in (
            "update public.assessments set total_score = 100 where assessment_id = %s",
            "update public.assessment_evidence set score = 15 where assessment_id = %s",
            "insert into public.assessments (student_id, trainer_id, attempt_number, target_role, total_score, "
            "readiness_category) select student_id, trainer_id, 99, target_role, 100, 'A' from public.assessments "
            "where assessment_id = %s",
        ):
            with db.transaction(force_rollback=True):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    db.execute(stmt, (aid,))


def test_only_conducting_trainer_can_delete_assessment(db):
    with as_user(db, "authenticated", TRAINER_UID):
        aid = db.execute("select public.create_assessment(%s::jsonb)", (payload(),)).fetchone()[0]
        db.execute("set local role postgres")  # keep row visible across role switch
        db.execute("select set_config('request.jwt.claim.sub', %s, true)", (TRAINER2_UID,))
        db.execute("set local role authenticated")
        deleted = db.execute("delete from public.assessments where assessment_id = %s", (aid,)).rowcount
        assert deleted == 0
        db.execute("select set_config('request.jwt.claim.sub', %s, true)", (TRAINER_UID,))
        assert db.execute("delete from public.assessments where assessment_id = %s", (aid,)).rowcount == 1


def test_category_must_match_total_even_for_admin(db):
    with db.transaction(force_rollback=True):
        trainer = db.execute("select trainer_id from public.trainers limit 1").fetchone()[0]
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute(
                "insert into public.assessments (student_id, trainer_id, attempt_number, target_role, "
                "total_score, readiness_category) values (%s, %s, 50, 'Data Analyst', 84, 'A')",
                (STUDENT_ID, trainer),
            )


def test_standard_questions_read_only_custom_allowed(db):
    with as_user(db, "authenticated", TRAINER_UID):
        updated = db.execute(
            "update public.interview_questions set question_text = 'Changed?' where not is_custom"
        ).rowcount
        assert updated == 0
        tid = db.execute("select public.current_trainer_id()").fetchone()[0]
        db.execute(
            "insert into public.interview_questions (category, question_text, is_custom, created_by) "
            "values ('hr', 'What motivates you at work?', true, %s)",
            (tid,),
        )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute(
                "insert into public.interview_questions (category, question_text, is_custom, created_by) "
                "values ('hr', 'Sneaky standard question?', false, %s)",
                (tid,),
            )


def test_drafts_are_private_to_owner(db):
    with as_user(db, "authenticated", TRAINER_UID):
        tid = db.execute("select public.current_trainer_id()").fetchone()[0]
        db.execute(
            "insert into public.assessment_drafts (trainer_id, student_id, payload) values (%s, %s, '{}')",
            (tid, STUDENT_ID),
        )
        db.execute("select set_config('request.jwt.claim.sub', %s, true)", (TRAINER2_UID,))
        assert db.execute("select count(*) from public.assessment_drafts").fetchone()[0] == 0


def test_trainer_cannot_escalate_or_reactivate(db):
    with as_user(db, "authenticated", TRAINER_UID):
        with db.transaction(force_rollback=True):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute("update public.trainers set is_active = true")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute(
                "insert into public.trainers (auth_user_id, full_name, email) values (%s, 'Me', 'me@example.com')",
                (INTRUDER_UID,),
            )


def test_trainer_can_rename_self_only(db):
    with as_user(db, "authenticated", TRAINER_UID):
        assert db.execute("update public.trainers set full_name = 'Renamed' ").rowcount == 1


def test_resume_storage_requires_trainer(db):
    with as_user(db, "authenticated", INTRUDER_UID):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute("insert into storage.objects (bucket_id, name) values ('resumes', 'x/y.pdf')")
    with as_user(db, "authenticated", TRAINER_UID):
        db.execute("insert into storage.objects (bucket_id, name) values ('resumes', 'x/y.pdf')")
        assert db.execute("select public from storage.buckets where id = 'resumes'").fetchone()[0] is False


def _quiz(correct: int, total: int = 10) -> list[dict]:
    return [{"qid": f"q{i}", "topic": "ml", "is_correct": i < correct} for i in range(total)]


def test_ml_dl_marks_are_added_to_the_hr_score_by_the_database(db):
    with as_user(db, "authenticated", TRAINER_UID):
        aid = db.execute("select public.create_assessment(%s::jsonb)",
                         (payload(quiz_responses=_quiz(12, 15)),)).fetchone()[0]
        row = db.execute("select total_score, quiz_correct, quiz_total, final_score, final_max, readiness_category "
                         "from public.assessments where assessment_id = %s", (aid,)).fetchone()
        assert row == (80, 12, 15, 92, 115, "B")  # 80 + 12 = 92 / 115; category from HR 80


def test_ml_dl_marks_never_change_the_category(db):
    reduced = {"resume_quality": 8, "behavioural": 8}  # 100 - 16 = HR 84 (Category B)
    nearly = [{"criterion_key": k, "score": v - reduced.get(k, 0)} for k, v in CRITERIA.items()]
    with as_user(db, "authenticated", TRAINER_UID):
        aid = db.execute("select public.create_assessment(%s::jsonb)",
                         (payload(scores=nearly, quiz_responses=_quiz(15, 15)),)).fetchone()[0]
        row = db.execute("select total_score, final_score, final_max, readiness_category from public.assessments "
                         "where assessment_id = %s", (aid,)).fetchone()
        assert row == (84, 99, 115, "B")


def test_category_must_follow_hr_score_even_for_admin(db):
    with db.transaction(force_rollback=True):
        trainer = db.execute("select trainer_id from public.trainers limit 1").fetchone()[0]
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute(
                "insert into public.assessments (student_id, trainer_id, attempt_number, target_role, total_score, "
                "quiz_correct, quiz_total, readiness_category) values (%s, %s, 61, 'Data Analyst', 84, 15, 15, 'A')",
                (STUDENT_ID, trainer))


def test_no_quiz_means_final_equals_hr_score(db):
    with as_user(db, "authenticated", TRAINER_UID):
        aid = db.execute("select public.create_assessment(%s::jsonb)", (payload(),)).fetchone()[0]
        row = db.execute("select final_score, final_max, quiz_total, readiness_category from public.assessments "
                         "where assessment_id = %s", (aid,)).fetchone()
        assert row == (80, 100, None, "B")


def test_quiz_size_limit(db):
    with as_user(db, "authenticated", TRAINER_UID):
        with pytest.raises(psycopg.errors.InvalidParameterValue, match="at most 50"):
            db.execute("select public.create_assessment(%s::jsonb)", (payload(quiz_responses=_quiz(1, 51)),))


def test_final_score_cannot_be_written_directly(db):
    with db.transaction(force_rollback=True):
        trainer = db.execute("select trainer_id from public.trainers limit 1").fetchone()[0]
        with pytest.raises(psycopg.errors.GeneratedAlways):
            db.execute(
                "insert into public.assessments (student_id, trainer_id, attempt_number, target_role, total_score, "
                "final_score, readiness_category) values (%s, %s, 60, 'Data Analyst', 50, 99, 'A')", (STUDENT_ID, trainer))
