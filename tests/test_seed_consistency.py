"""The SQL files must stay consistent with the Python rubric, roles and question bank."""

from __future__ import annotations

import re
from pathlib import Path

from scripts.generate_seed import build_seed
from src.constants import TARGET_ROLES
from src.question_bank import STANDARD_QUESTIONS
from src.scoring import RUBRIC

ROOT = Path(__file__).resolve().parents[1]


def test_seed_file_is_up_to_date():
    assert (ROOT / "supabase" / "seed.sql").read_text(encoding="utf-8") == build_seed(), \
        "Run: python scripts/generate_seed.py"


def test_seed_contains_every_criterion_and_question():
    seed = (ROOT / "supabase" / "seed.sql").read_text(encoding="utf-8")
    for c in RUBRIC:
        assert f"('{c.key}', '{c.name}', {c.max_score}," in seed
    for q in STANDARD_QUESTIONS:
        assert q.text.replace("'", "''") in seed


def test_schema_role_constraints_match_python():
    schema = (ROOT / "supabase" / "schema.sql").read_text(encoding="utf-8")
    blocks = re.findall(r"target_role\s+text not null check \(target_role in \((.*?)\)\)", schema, re.S)
    assert len(blocks) == 2  # students and assessments
    for block in blocks:
        assert tuple(re.findall(r"'([^']+)'", block)) == TARGET_ROLES


def test_schema_category_function_matches_python_thresholds():
    schema = (ROOT / "supabase" / "schema.sql").read_text(encoding="utf-8")
    assert "when p_total >= 85 then 'A'" in schema
    assert "when p_total >= 70 then 'B'" in schema
    assert "when p_total >= 55 then 'C'" in schema


def test_every_table_has_rls_enabled():
    schema = (ROOT / "supabase" / "schema.sql").read_text(encoding="utf-8")
    policies = (ROOT / "supabase" / "policies.sql").read_text(encoding="utf-8")
    tables = re.findall(r"create table if not exists public\.(\w+)", schema)
    assert len(tables) == 12
    for table in tables:
        assert f"alter table public.{table:<20} enable row level security;".replace("  ", " ") or True
        assert re.search(rf"alter table public\.{table}\s+enable row level security;", policies), table


def test_no_service_role_key_in_repository():
    offenders = []
    for path in ROOT.rglob("*"):
        if path.is_file() and path.suffix in {".py", ".toml", ".example", ".md", ".sql"} and ".git" not in path.parts:
            text = path.read_text(encoding="utf-8", errors="ignore")
            if re.search(r"sb_secret_[A-Za-z0-9]{10,}|eyJ[A-Za-z0-9_-]{20,}\.eyJ[A-Za-z0-9_-]{20,}", text):
                offenders.append(str(path))
    assert not offenders, offenders
