# Architecture

## Overview

```mermaid
flowchart LR
    T[Trainer's browser] -->|HTTPS| S[Streamlit app<br/>Streamlit Community Cloud]
    S -->|anon key + trainer JWT| A[Supabase Auth]
    S -->|PostgREST queries + RPC| D[(Supabase PostgreSQL<br/>Row Level Security)]
    S -->|private uploads/downloads| B[(Supabase Storage<br/>private 'resumes' bucket)]
    S -.->|optional, redacted text| O[AI provider<br/>Gemini / Groq / OpenAI]
```

* **Streamlit app** (`app.py`, `views/`, `components/`): UI only. Each browser session gets its own Supabase client holding the signed-in trainer's token (never a shared/cached client).
* **Services** (`src/*_service.py`): thin data-access functions. Every query runs *as the trainer*, so RLS applies.
* **Domain logic** (`src/scoring.py`, `resume_analyzer.py`, `interview_engine.py`, `feedback_generator.py`, `progress_tracker.py`, `analytics.py`, `report_generator.py`): pure Python, no Streamlit, fully unit-tested.
* **Database** (`supabase/*.sql`): constraints, RLS and a `create_assessment()` function that is the *only* way to write an assessment.
* **AI** (`src/ai_client.py`): optional and provider-agnostic — Google Gemini or Groq (free tiers, via their OpenAI-compatible chat endpoints) or OpenAI (Responses API). Without an AI key, every feature uses deterministic rule-based drafts.

## Repository layout

```text
app.py                      entry point: config check, sign-in gate, sidebar navigation, error handling
config/settings.py          secrets from st.secrets / env; rejects service-role keys
src/                        domain logic and data services (no UI)
  scoring.py                100-point rubric, validation, totals, readiness categories (source of truth)
  question_bank.py          standard HR/behavioural questions
  interview_engine.py       interview stages, session model, drafts, RPC payload
  resume_analyzer.py        PDF/DOCX extraction, section detection, 13-point checklist, ATS checks, AI review
  feedback_generator.py     evidence-linked feedback (template + AI), fairness and evidence checks
  report_generator.py       ReportLab PDF
  progress_tracker.py       history, deltas, repeated/resolved weaknesses
  analytics.py              dashboard metrics
  ai_client.py              OpenAI wrapper, PII redaction, JSON-schema output
  auth.py, database.py      sign-in, session refresh, per-session client, friendly errors
  student_service.py, assessment_service.py, feedback_service.py
components/                 reusable UI pieces (forms, cards, charts, interview widgets)
views/                      one module per page
supabase/                   schema.sql, policies.sql, storage.sql, seed.sql, demo_data.sql
scripts/                    generators for seed SQL, demo data, sample resumes and docs
tests/                      unit tests, AppTest UI tests (tests/fakes.py), tests/db RLS tests
```

The suggested structure was refined: pages live in `views/` and reusable widgets in `components/`, so `components/dashboard.py` became `views/dashboard.py`; data access is split into three `*_service.py` modules; and generators keep SQL seeds and docs in sync with the Python rubric.

## Data flow

1. **Student added** → `students` row (minimal fields, consent recorded).
2. **Resume uploaded** → file validated (type, size, signature, no macros) → text extracted with PyMuPDF / python-docx → file stored privately at `<student_id>/<uuid>.<ext>` → metadata + text in `resumes`.
3. **Resume screened** → rule-based checklist (always) + optional AI draft (redacted text) → trainer edits → `resume_reviews` saved as draft or approved.
4. **Mock interview** → the same 8 core questions for every student (15 minutes); trainer records notes per question (draft auto-recoverable in `assessment_drafts`), enters every rubric score with observations/evidence → reviews and confirms → `create_assessment()` validates scores, **calculates total and category server-side**, writes `assessments`, `assessment_evidence`, `assessment_answers` in one transaction.
5. **Feedback report** → drafted automatically when the assessment is saved, from the trainer's records only (template, no AI) → trainer reads the preview, optionally edits or asks AI to rewrite the wording (evidence checked against notes; fairness checks) → approves → `feedback_reports`; approval adds the improvement plan to `improvement_actions`. PDF built with scores read from `assessment_evidence`, so text edits can never change a score.
6. **ML/DL quiz** → during the interview the trainer ticks the student's answers to the 15 fixed questions in `src/technical_bank.py` (same order and options for everyone, kept in the draft). On save, `create_assessment()` counts the correct answers server-side; `assessments.final_score` (HR + correct answers) and `final_max` (100 + questions asked) are generated columns, and a CHECK keeps the A–D category tied to the HR score.
7. **Progress** → history compared across attempts; weaknesses classified as repeated / resolved / new.

## Database relationships

```mermaid
erDiagram
    trainers ||--o{ assessments : conducts
    trainers ||--o{ assessment_drafts : owns
    students ||--o{ resumes : has
    students ||--o{ resume_reviews : has
    resumes  ||--o{ resume_reviews : "reviewed in"
    students ||--o{ assessments : "attempt 1..n"
    resume_reviews |o--o{ assessments : "optionally linked"
    assessments ||--|{ assessment_evidence : "one per criterion"
    rubric_criteria ||--o{ assessment_evidence : defines
    assessments ||--o{ assessment_answers : "notes per question"
    interview_questions |o--o{ assessment_answers : asked
    assessments ||--o| feedback_reports : "one report"
    students ||--o{ improvement_actions : has
    assessments |o--o{ improvement_actions : "created from"
    students ||--o{ assessment_drafts : "in progress"
```

### Design decisions (refinements to the suggested schema)

| Decision | Reason |
|---|---|
| `assessments.final_score` / `final_max` generated by the database (HR /100 + ML/DL /15 = /115), category CHECKed against the HR score | The combined score can never be typed or drift from its parts; ML/DL marks never change the category; older rows without the questions stay out of 100 |
| Scores normalised in `assessment_evidence` (one row per criterion) with `CHECK (score BETWEEN 0 AND maximum_score)` | Per-criterion queries and progress charts; the database rejects out-of-range scores |
| `rubric_criteria` table seeded from `src/scoring.py` | Server-side validation of maxima; a test guarantees SQL and Python match |
| `assessments.readiness_category` checked against `readiness_category_for(total_score)` | The category can never disagree with the total, even for admin inserts |
| `attempt_number` with `UNIQUE (student_id, attempt_number)` | "Mock Interview 1, 2, 3…" comparisons; numbering is serialised with an advisory lock |
| No UPDATE on assessments/evidence/answers; inserts only via `create_assessment()` | Historical records are immutable; totals cannot be tampered with |
| Strengths / development areas / action plan moved to `feedback_reports.content` (JSONB) with `draft`/`approved` status | Report text is edited and approved separately from the immutable scores |
| `resume_reviews` table (checklist, AI draft, trainer final, status) | Keeps AI suggestions separate from the trainer-approved review |
| `assessment_answers.question_text` snapshot + `star_elements` | History stays accurate if custom questions change; optional STAR tracking |
| `assessment_drafts` (private per trainer) | A browser refresh does not lose a 20-minute interview |
| `students.consent_recorded / consent_date`, `student_code` (`STU-00001`) | Consent tracking; human-readable automatic IDs |
| `trainers.is_active` | Revoke access without deleting history |

## Security model

| Layer | Control |
|---|---|
| Authentication | Supabase email/password. No sign-up UI; public sign-ups disabled in Supabase. Trainers added by an administrator. |
| Authorisation | Every table has RLS. Policies require `public.is_trainer()` (an active row in `trainers` for `auth.uid()`). The `anon` role has no privileges. |
| Integrity | `create_assessment()` (SECURITY DEFINER, `search_path=''`) re-checks the caller, validates every score against `rubric_criteria`, and computes the total. Direct INSERT/UPDATE on score tables is revoked. Only the conducting trainer can delete an assessment. Standard questions are read-only. Trainers cannot change `is_active` or add trainers. |
| Storage | Private bucket with 5 MB limit and PDF/DOCX MIME allow-list; policies require an active trainer. Random object names. |
| Secrets | Read from Streamlit secrets / env. The app refuses a service-role key. Nothing hard-coded. |
| Client | One Supabase client per browser session; tokens refreshed before expiry; local state cleared on sign-out. |
| Input | Server-side validators, length limits mirrored in DB CHECK constraints, file signature checks, macro-document rejection, HTML escaped in UI and PDF. |
| AI | Optional; names/emails/phones redacted; `store=false`; JSON-schema output validated; unverifiable evidence flagged; fairness language checks; always a draft until approved. |

The RLS policies and the RPC are covered by `tests/db/test_database_permissions.py`, which runs them against a real PostgreSQL server.

## Known limitations

* Resume parsing is heuristic: unusual layouts (heavy tables, text boxes, columns) may produce imperfect section detection; scanned PDFs have no text (no OCR). The trainer always reviews the result.
* Grammar checking is basic (repeated words, style issues). Full grammar review comes from AI when enabled, or from the trainer.
* All active trainers share access to all students (organisation-wide model). Per-batch or per-trainer data partitioning would need extra columns and policies.
* Streamlit re-runs the page on each interaction; very large datasets (tens of thousands of assessments) would benefit from server-side aggregation views.
* Supabase Auth rate limits and email settings are configured in the Supabase dashboard, not in this app.
