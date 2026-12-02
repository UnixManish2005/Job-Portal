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


def _block(sql: str, start: str, end: str) -> str:
    i = sql.index(start)
    return sql[i:sql.index(end, i)].strip()


def test_upgrade_file_matches_schema():
    schema = (ROOT / "supabase" / "schema.sql").read_text(encoding="utf-8")
    upgrade = (ROOT / "supabase" / "upgrade_ml_dl_quiz.sql").read_text(encoding="utf-8")
    fn = "create or replace function public.create_assessment(p_payload jsonb)"
    assert _block(schema, fn, "$$;") == _block(upgrade, fn, "$$;")
    for generated in ("final_score integer generated always as (total_score + coalesce(quiz_correct, 0)) stored",
                      "final_max integer generated always as (100 + coalesce(quiz_total, 0)) stored"):
        assert " ".join(generated.split()) in " ".join(schema.split())
        assert " ".join(generated.split()) in " ".join(upgrade.split())
    assert "readiness_category_for_score" not in schema


def test_final_score_rules_match_python():
    from src.scoring import final_max, final_score, readiness_category

    schema = (ROOT / "supabase" / "schema.sql").read_text(encoding="utf-8")
    assert "check (readiness_category = public.readiness_category_for(total_score))" in schema
    assert final_score(80, 12, 15) == 80 + 12 and final_max(15) == 100 + 15 and final_max(None) == 100
    assert readiness_category(84).code == "B"  # category from the HR score only


def test_no_service_role_key_in_repository():
    offenders = []
    for path in ROOT.rglob("*"):
        if path.is_file() and path.suffix in {".py", ".toml", ".example", ".md", ".sql"} and ".git" not in path.parts:
            text = path.read_text(encoding="utf-8", errors="ignore")
            if re.search(r"sb_secret_[A-Za-z0-9]{10,}|eyJ[A-Za-z0-9_-]{20,}\.eyJ[A-Za-z0-9_-]{20,}", text):
                offenders.append(str(path))
    assert not offenders, offenders
