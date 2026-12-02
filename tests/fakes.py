"""In-memory stand-in for the Supabase client, used by UI and service tests.

It implements only the subset of the supabase-py API this app uses
(table/select/eq/in_/or_/order/limit/insert/update/upsert/delete, rpc,
storage and auth.get_session/sign_out). The create_assessment RPC mirrors
the SQL function: it validates scores and calculates the total and category.
Row Level Security is NOT simulated here — see tests/db for real RLS tests.
"""

from __future__ import annotations

import copy
import re
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from src.scoring import RUBRIC, RUBRIC_BY_KEY, readiness_category

RELATIONS = {
    ("assessments", "students"): ("students", "student_id", "student_id"),
    ("assessments", "trainers"): ("trainers", "trainer_id", "trainer_id"),
    ("assessment_drafts", "students"): ("students", "student_id", "student_id"),
    ("feedback_reports", "approver"): ("trainers", "approved_by", "trainer_id"),
    ("technical_assessments", "students"): ("students", "student_id", "student_id"),
    ("technical_assessments", "trainers"): ("trainers", "trainer_id", "trainer_id"),
}
PRIMARY_KEYS = {
    "students": "student_id", "trainers": "trainer_id", "resumes": "resume_id", "resume_reviews": "review_id",
    "assessments": "assessment_id", "assessment_evidence": "evidence_id", "assessment_answers": "answer_id",
    "feedback_reports": "report_id", "improvement_actions": "action_id", "assessment_drafts": "draft_id",
    "interview_questions": "question_id", "rubric_criteria": "criterion_key",
    "technical_assessments": "technical_id",
}
CASCADE = {
    "students": [("resumes", "student_id"), ("resume_reviews", "student_id"), ("assessments", "student_id"),
                 ("improvement_actions", "student_id"), ("assessment_drafts", "student_id"),
                 ("technical_assessments", "student_id")],
    "assessments": [("assessment_evidence", "assessment_id"), ("assessment_answers", "assessment_id"),
                    ("feedback_reports", "assessment_id")],
    "resumes": [("resume_reviews", "resume_id")],
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Response:
    data: Any


class FakeAPIError(Exception):
    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.message = message
        self.code = code


class Query:
    def __init__(self, db: "FakeDB", table: str):
        self.db, self.table = db, table
        self.op, self.payload, self.on_conflict = "select", None, None
        self.filters: list = []
        self.orders: list[tuple[str, bool]] = []
        self.limit_n: int | None = None
        self.embeds: list[tuple[str, str]] = []

    # -- builders --------------------------------------------------------
    def select(self, columns: str = "*"):
        for alias, rel in re.findall(r"(?:(\w+):)?(\w+)(?:![\w]+)?\(", columns):
            self.embeds.append((alias or rel, alias or rel))
        return self

    def eq(self, col, value):
        self.filters.append(lambda r: r.get(col) == value)
        return self

    def in_(self, col, values):
        values = set(values)
        self.filters.append(lambda r: r.get(col) in values)
        return self

    def or_(self, expr: str):
        parts = []
        for clause in expr.split(","):
            col, _, pattern = clause.split(".", 2)
            needle = pattern.strip("%").lower()
            parts.append((col, needle))
        self.filters.append(lambda r: any(needle in str(r.get(col) or "").lower() for col, needle in parts))
        return self

    def order(self, col, desc: bool = False):
        self.orders.append((col, desc))
        return self

    def limit(self, n):
        self.limit_n = n
        return self

    def insert(self, payload):
        self.op, self.payload = "insert", payload
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def upsert(self, payload, on_conflict: str | None = None):
        self.op, self.payload, self.on_conflict = "upsert", payload, on_conflict
        return self

    def delete(self):
        self.op = "delete"
        return self

    # -- execution -------------------------------------------------------
    def _matches(self, row) -> bool:
        return all(f(row) for f in self.filters)

    def execute(self) -> Response:
        rows = self.db.tables.setdefault(self.table, [])
        if self.op == "insert":
            items = self.payload if isinstance(self.payload, list) else [self.payload]
            return Response([self.db.insert(self.table, item) for item in items])
        if self.op == "upsert":
            keys = (self.on_conflict or PRIMARY_KEYS[self.table]).split(",")
            existing = next((r for r in rows if all(r.get(k) == self.payload.get(k) for k in keys)), None)
            if existing:
                existing.update(copy.deepcopy(self.payload))
                existing["updated_at"] = now_iso()
                return Response([copy.deepcopy(existing)])
            return Response([self.db.insert(self.table, self.payload)])
        matched = [r for r in rows if self._matches(r)]
        if self.op == "update":
            for r in matched:
                r.update(copy.deepcopy(self.payload))
                if "updated_at" in r:
                    r["updated_at"] = now_iso()
            return Response([copy.deepcopy(r) for r in matched])
        if self.op == "delete":
            for r in matched:
                self.db.delete(self.table, r)
            return Response([copy.deepcopy(r) for r in matched])
        result = [copy.deepcopy(r) for r in matched]
        for col, desc in reversed(self.orders):
            result.sort(key=lambda r: (r.get(col) is None, str(r.get(col))), reverse=desc)
        if self.limit_n is not None:
            result = result[: self.limit_n]
        for alias, rel in self.embeds:
            spec = RELATIONS.get((self.table, rel))
            if not spec:
                continue
            target, local, remote = spec
            for r in result:
                found = next((t for t in self.db.tables.get(target, []) if t.get(remote) == r.get(local)), None)
                r[alias] = copy.deepcopy(found) if found else None
        return Response(result)


class RPC:
    def __init__(self, db: "FakeDB", name: str, params: dict):
        self.db, self.name, self.params = db, name, params

    def execute(self) -> Response:
        if self.name != "create_assessment":
            raise FakeAPIError(f"Unknown function {self.name}", "PGRST202")
        return Response(self.db.create_assessment(self.params["p_payload"]))


class Bucket:
    def __init__(self, db: "FakeDB", name: str):
        self.db, self.name = db, name

    def upload(self, path, data, options=None):
        self.db.files[path] = bytes(data)
        return {"path": path}

    def download(self, path):
        if path not in self.db.files:
            raise FakeAPIError("Object not found", "404")
        return self.db.files[path]

    def remove(self, paths):
        for p in paths:
            self.db.files.pop(p, None)
        return [{"name": p} for p in paths]


class Storage:
    def __init__(self, db):
        self.db = db

    def from_(self, name):
        return Bucket(self.db, name)


class Auth:
    def get_session(self):
        return object()

    def sign_out(self):
        return None


class FakeDB:
    def __init__(self, trainer_id: str):
        self.trainer_id = trainer_id
        self.tables: dict[str, list[dict]] = {k: [] for k in PRIMARY_KEYS}
        self.files: dict[str, bytes] = {}
        self._code = 0

    def insert(self, table: str, item: dict) -> dict:
        row = copy.deepcopy(item)
        pk = PRIMARY_KEYS[table]
        row.setdefault(pk, str(uuid.uuid4()))
        row.setdefault("created_at", now_iso())
        if table in {"students", "resume_reviews", "feedback_reports", "improvement_actions", "assessment_drafts"}:
            row.setdefault("updated_at", now_iso())
        if table == "students":
            if any(s["email"].lower() == row["email"].lower() for s in self.tables["students"]):
                raise FakeAPIError("duplicate key value violates unique constraint", "23505")
            self._code += 1
            row.setdefault("student_code", f"STU-{self._code:05d}")
        if table == "resumes":
            row.setdefault("uploaded_at", now_iso())
        if table == "technical_assessments":  # mirrors the generated column and CHECK constraints
            from src.technical_quiz import level_for, percent

            if any(r["student_id"] == row["student_id"] and r["attempt_number"] == row["attempt_number"]
                   for r in self.tables[table]):
                raise FakeAPIError("duplicate key value violates unique constraint", "23505")
            if level_for(row["correct_count"], row["total_questions"]).key != row["level"]:
                raise FakeAPIError("violates check constraint technical_level_matches_score", "23514")
            row["score_percent"] = float(percent(row["correct_count"], row["total_questions"]))
        if table == "improvement_actions":
            row.setdefault("completion_status", "pending")
            row.setdefault("completion_evidence", None)
            row.setdefault("completed_at", None)
        self.tables[table].append(row)
        return copy.deepcopy(row)

    def delete(self, table: str, row: dict) -> None:
        self.tables[table] = [r for r in self.tables[table] if r is not row]
        pk = PRIMARY_KEYS[table]
        for child, fk in CASCADE.get(table, []):
            for c in [r for r in self.tables[child] if r.get(fk) == row[pk]]:
                self.delete(child, c)

    def create_assessment(self, payload: dict) -> str:
        scores = {s["criterion_key"]: s["score"] for s in payload["scores"]}
        if set(scores) != set(RUBRIC_BY_KEY) or len(payload["scores"]) != len(RUBRIC):
            raise FakeAPIError("Every rubric criterion must be scored exactly once", "22023")
        for key, value in scores.items():
            if not isinstance(value, int) or not 0 <= value <= RUBRIC_BY_KEY[key].max_score:
                raise FakeAPIError(f"Score for {key} out of range", "22023")
        total = sum(scores.values())
        quiz = payload.get("quiz_responses") or []
        quiz_total = len(quiz) or None
        quiz_correct = sum(1 for q in quiz if q.get("is_correct")) if quiz else None
        from src.scoring import final_max, final_score  # mirrors the generated columns
        sid = payload["student_id"]
        attempt = 1 + max([a["attempt_number"] for a in self.tables["assessments"] if a["student_id"] == sid] or [0])
        a = self.insert("assessments", {
            "student_id": sid, "trainer_id": self.trainer_id, "resume_review_id": payload.get("resume_review_id"),
            "attempt_number": attempt, "assessment_date": payload.get("assessment_date") or date.today().isoformat(),
            "target_role": payload["target_role"], "duration_minutes": payload.get("duration_minutes"),
            "total_score": total, "quiz_correct": quiz_correct, "quiz_total": quiz_total, "quiz_responses": quiz,
            "final_score": final_score(total, quiz_correct, quiz_total), "final_max": final_max(quiz_total),
            "readiness_category": readiness_category(total).code,
            "overall_notes": payload.get("overall_notes"), "technical_note": payload.get("technical_note"),
        })
        for s in payload["scores"]:
            self.insert("assessment_evidence", {
                "assessment_id": a["assessment_id"], "criterion_key": s["criterion_key"], "score": s["score"],
                "maximum_score": RUBRIC_BY_KEY[s["criterion_key"]].max_score,
                "observation": s.get("observation") or None, "candidate_evidence": s.get("candidate_evidence") or None,
            })
        for ans in payload.get("answers") or []:
            self.insert("assessment_answers", dict(ans, assessment_id=a["assessment_id"]))
        self.tables["assessment_drafts"] = [d for d in self.tables["assessment_drafts"]
                                            if not (d["student_id"] == sid and d["trainer_id"] == self.trainer_id)]
        return a["assessment_id"]


class FakeSupabase:
    def __init__(self, db: FakeDB):
        self.db = db
        self.auth = Auth()
        self.storage = Storage(db)

    def table(self, name: str) -> Query:
        return Query(self.db, name)

    def rpc(self, name: str, params: dict) -> RPC:
        return RPC(self.db, name, params)


def seeded_client() -> tuple[FakeSupabase, str]:
    """A fake client with one trainer, the question bank and two fictional students."""
    from src.question_bank import STANDARD_QUESTIONS

    trainer_id = str(uuid.uuid4())
    db = FakeDB(trainer_id)
    db.insert("trainers", {"trainer_id": trainer_id, "auth_user_id": str(uuid.uuid4()), "full_name": "Demo Trainer",
                           "email": "trainer@example.com", "is_active": True})
    for q in STANDARD_QUESTIONS:
        db.insert("interview_questions", {
            "category": q.category, "question_text": q.text, "guidance": q.guidance, "criterion_key": q.criterion_key,
            "star_applicable": q.star_applicable, "is_custom": False, "is_active": True, "display_order": q.display_order,
        })
    for name, email, role in (("Aarav Demo", "aarav.demo@example.com", "Data Analyst"),
                              ("Priya Sample", "priya.sample@example.com", "AI/ML Engineer")):
        db.insert("students", {"full_name": name, "email": email, "phone": None, "college": "Demo Institute of Technology",
                               "course": "MCA", "graduation_year": 2026, "target_role": role, "consent_recorded": True,
                               "consent_date": date.today().isoformat(), "notes": None, "created_by": trainer_id})
    return FakeSupabase(db), trainer_id
