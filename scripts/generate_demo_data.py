"""Generate supabase/demo_data.sql — FICTIONAL demonstration data only.

All names, emails and colleges are invented (emails use the reserved
example.com domain). Run the generated SQL in the Supabase SQL editor AFTER
creating at least one trainer; demo assessments are attributed to the
earliest-created trainer.

    python scripts/generate_demo_data.py
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.scoring import RUBRIC, RUBRIC_BY_KEY, summarise_scores  # noqa: E402

OUTPUT = ROOT / "supabase" / "demo_data.sql"
TODAY = date(2026, 11, 30)

STUDENTS = [
    {
        "id": "00000000-0000-4000-8000-000000000101",
        "name": "Aarav Demo", "email": "aarav.demo@example.com", "phone": None,
        "college": "Demo Institute of Technology", "course": "MCA", "year": 2026,
        "role": "Data Analyst",
    },
    {
        "id": "00000000-0000-4000-8000-000000000102",
        "name": "Priya Sample", "email": "priya.sample@example.com", "phone": "+91 90000 00001",
        "college": "Sample College of Engineering", "course": "B.Tech Computer Engineering", "year": 2026,
        "role": "AI/ML Engineer",
    },
    {
        "id": "00000000-0000-4000-8000-000000000103",
        "name": "Rohan Example", "email": "rohan.example@example.com", "phone": None,
        "college": "Example University", "course": "BSc Computer Science", "year": 2025,
        "role": "Python Developer",
    },
    {
        "id": "00000000-0000-4000-8000-000000000104",
        "name": "Meera Placeholder", "email": "meera.placeholder@example.com", "phone": None,
        "college": "Demo Institute of Technology", "course": "BCA", "year": 2027,
        "role": "Software Developer",
    },
]

OBS = {
    "resume_quality": (
        "Projects listed with tools used; personal contribution stated for 1 of 3 projects.",
        "When asked about the sales dashboard project, explained data cleaning steps but not the final outcome.",
    ),
    "self_introduction": (
        "Introduction followed resume order; link to target role came only at the end.",
        "Spoke for about 40 seconds; mentioned degree and one project.",
    ),
    "communication": (
        "Needed two follow-up prompts to describe their role in the group project.",
        "Answered the deadline question directly with a clear example.",
    ),
    "behavioural": (
        "Teamwork answer described the team's work using 'we' throughout; own actions unclear.",
        "Mistake question: described a data-entry error, how it was found and the checklist introduced afterwards.",
    ),
    "situational": (
        "For a missed deadline, said they would inform the manager early and propose a revised plan.",
        "Ethical scenario: recognised the confidentiality issue but was unsure whom to escalate to.",
    ),
    "professionalism": (
        "Calm and respectful throughout; acknowledged a question they could not answer instead of guessing.",
        "Understated own contribution in the internship discussion.",
    ),
    "career_clarity": (
        "Explained interest in analytics through a college project; three-year goal was general.",
        "Described completed online course and practice dashboards as preparation.",
    ),
    "etiquette": (
        "Joined on time, greeted the interviewer, asked one question about team structure.",
        "Did not ask any questions at the close.",
    ),
}

# Per student: list of (days_ago, scores dict in rubric order).
ASSESSMENTS = {
    STUDENTS[0]["id"]: [
        (56, [9, 6, 9, 11, 8, 6, 5, 4]),     # 58 -> C
        (35, [11, 7, 11, 14, 10, 7, 7, 4]),  # 71 -> B
        (7,  [13, 9, 13, 17, 13, 9, 8, 5]),  # 87 -> A
    ],
    STUDENTS[1]["id"]: [
        (40, [7, 5, 8, 9, 7, 5, 5, 3]),      # 49 -> D
        (12, [9, 6, 10, 12, 9, 7, 6, 4]),    # 63 -> C
    ],
    STUDENTS[2]["id"]: [
        (20, [12, 8, 11, 15, 11, 7, 8, 4]),  # 76 -> B
    ],
}

ANSWER_TEMPLATES = [
    ("introduction", "Tell me about yourself.",
     "Summarised degree, two projects and interest in the role.",
     "Clear order: education then projects.",
     "Link to the target role came late; open with the role you want.",
     [], 10),
    ("behavioural", "Describe a situation where you worked in a team.",
     "Group project on a college event dashboard; described tasks split among four members.",
     "Gave a real, recent example.",
     "Used 'we' throughout; explain your own actions and the result.",
     ["situation", "task"], 40),
    ("situational", "What would you do if you could not complete a task before the deadline?",
     "Would inform the manager early, explain the blocker and suggest a revised timeline.",
     "Prioritised early communication.",
     "Could add how they would prioritise remaining work.",
     [], 110),
]


def q(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def assessment_uuid(student_index: int, attempt: int) -> str:
    return f"00000000-0000-4000-8000-0000000{student_index:02d}{attempt:03d}"


def build() -> str:
    out = [
        "-- =============================================================================",
        "-- OPTIONAL FICTIONAL DEMO DATA — contains no real student information.",
        "-- GENERATED by scripts/generate_demo_data.py. Run after creating a trainer.",
        "-- Remove later with:  delete from public.students where email like '%@example.com';",
        "-- =============================================================================",
        "do $$",
        "declare",
        "  v_trainer uuid := (select trainer_id from public.trainers order by created_at limit 1);",
        "begin",
        "  if v_trainer is null then",
        "    raise exception 'Create a trainer first (see README: Create your first trainer).';",
        "  end if;",
        "",
    ]
    for s in STUDENTS:
        out.append(
            "  insert into public.students (student_id, full_name, email, phone, college, course, "
            "graduation_year, target_role, consent_recorded, consent_date, created_by) values ("
            f"{q(s['id'])}, {q(s['name'])}, {q(s['email'])}, {q(s['phone'])}, {q(s['college'])}, "
            f"{q(s['course'])}, {s['year']}, {q(s['role'])}, true, {q(str(TODAY - timedelta(days=60)))}, v_trainer) "
            "on conflict (student_id) do nothing;"
        )
    out.append("")
    for s_index, s in enumerate(STUDENTS, start=1):
        for attempt, (days_ago, values) in enumerate(ASSESSMENTS.get(s["id"], []), start=1):
            scores = {c.key: v for c, v in zip(RUBRIC, values)}
            summary = summarise_scores(scores)
            aid = assessment_uuid(s_index, attempt)
            adate = TODAY - timedelta(days=days_ago)
            out.append(
                "  insert into public.assessments (assessment_id, student_id, trainer_id, attempt_number, "
                "assessment_date, target_role, duration_minutes, total_score, readiness_category, "
                "overall_notes, technical_note) values ("
                f"{q(aid)}, {q(s['id'])}, v_trainer, {attempt}, {q(str(adate))}, {q(s['role'])}, 19, "
                f"{summary.total}, {q(summary.category.code)}, "
                f"{q(f'Demo mock interview {attempt}. Fictional notes for demonstration.')}, "
                f"{q('Technical assessment conducted separately.')}) on conflict (assessment_id) do nothing;"
            )
            for c in RUBRIC:
                obs_low, obs_high = OBS[c.key]
                pct = scores[c.key] / RUBRIC_BY_KEY[c.key].max_score
                observation = obs_high if pct >= 0.7 else obs_low
                out.append(
                    "  insert into public.assessment_evidence (assessment_id, criterion_key, score, "
                    "maximum_score, observation, candidate_evidence) values ("
                    f"{q(aid)}, {q(c.key)}, {scores[c.key]}, {c.max_score}, {q(observation)}, "
                    f"{q('Recorded during demo interview ' + str(attempt) + '.')}) "
                    "on conflict (assessment_id, criterion_key) do nothing;"
                )
            for cat, text, notes, pos, imp, star, order in ANSWER_TEMPLATES:
                star_sql = "array[" + ", ".join(q(x) for x in star) + "]::text[]" if star else "'{}'::text[]"
                out.append(
                    "  insert into public.assessment_answers (assessment_id, question_id, question_category, "
                    "question_text, display_order, candidate_response_notes, positive_observations, "
                    "improvement_observations, star_elements) select "
                    f"{q(aid)}, (select question_id from public.interview_questions where category = {q(cat)} "
                    f"and question_text = {q(text)}), {q(cat)}, {q(text)}, {order}, {q(notes)}, {q(pos)}, "
                    f"{q(imp)}, {star_sql} where not exists (select 1 from public.assessment_answers "
                    f"where assessment_id = {q(aid)} and question_text = {q(text)});"
                )
            out.append("")
    # Improvement actions for the first two students.
    actions = [
        (STUDENTS[0]["id"], assessment_uuid(1, 1), "behavioural",
         "Prepare three STAR stories that state your own actions with 'I' and end with a result.",
         "high", "completed", "Shared three written STAR stories with the trainer."),
        (STUDENTS[0]["id"], assessment_uuid(1, 2), "career_clarity",
         "Write a specific three-year goal linked to the data analyst role.", "medium", "pending", None),
        (STUDENTS[1]["id"], assessment_uuid(2, 2), "communication",
         "Practise 60-second answers: main point first, then one example.", "high", "in_progress", None),
        (STUDENTS[1]["id"], assessment_uuid(2, 2), "resume_quality",
         "Rewrite project bullets to show your personal contribution and outcome.", "high", "pending", None),
    ]
    for i, (sid, aid, crit, desc, prio, status, evidence) in enumerate(actions, start=1):
        completed = "now()" if status == "completed" else "null"
        out.append(
            "  insert into public.improvement_actions (action_id, student_id, assessment_id, criterion_key, "
            "action_description, priority, due_date, completion_status, completion_evidence, completed_at, "
            f"created_by) values ({q(f'00000000-0000-4000-8000-0000000900{i:02d}')}, {q(sid)}, {q(aid)}, "
            f"{q(crit)}, {q(desc)}, {q(prio)}, {q(str(TODAY + timedelta(days=14)))}, {q(status)}, "
            f"{q(evidence)}, {completed}, v_trainer) on conflict (action_id) do nothing;"
        )
    out += ["end $$;", ""]
    return "\n".join(out)


def main() -> None:
    OUTPUT.write_text(build(), encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
