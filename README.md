# Student Job Readiness Assessment Portal

A secure, trainer-only Streamlit application for evaluating freshers' and final-year students' **HR and job readiness** for AI/ML, Data Science, Software Development and IT roles. Trainers manage students, screen resumes (with optional AI assistance), run a structured 15-minute HR and behavioural mock interview with the same 8 questions for every student, score candidates on a consistent 100-point rubric, review and approve an automatically drafted evidence-based feedback PDF, and track improvement across mock interviews.

> **Final score:** each mock interview produces an HR interview score out of 100 (resume quality, communication, self-introduction, behavioural competencies, situational judgement, professionalism, career clarity and interview etiquette) plus 15 fixed ML/DL multiple-choice questions worth 1 mark each. **Final score = HR interview score (/100) + ML/DL questions (/15) = out of 115.** The readiness category (A–D) stays based on the HR score out of 100. Coding tests are not included.

## Features

| Module | What it does |
|---|---|
| Trainer authentication | Supabase email/password sign-in; no public registration; protected pages; Row Level Security on every table |
| Dashboard | Students, interviews completed, students assessed, interview-ready (A), requiring improvement (C/D), average score, recent assessments, category distribution (Plotly) |
| Students | Add / edit / search / filter by role, consent capture, private resume upload (PDF/DOCX), profile with history, full deletion for data requests |
| Resume screening | Text extraction, section detection, 13-point checklist, project-clarity and personal-contribution checks, role alignment (evidence only), ATS and date checks, optional AI draft with quote verification, trainer edit and approval |
| HR mock interview | 15-minute staged plan with live timer, a fixed set of 8 core questions for every student, five note fields per question, optional STAR tracking, recoverable drafts |
| ML/DL questions | The same 15 multiple-choice questions (8 machine learning + 7 deep learning) for every student, asked aloud in the interview's second tab; the trainer ticks the student's answer, marking is automatic and each correct answer adds 1 mark to the final score (out of 115). Can be switched off for non-ML roles (final is then out of 100). Missed questions, correct answers and practice tips appear in the PDF |
| Scoring | 100-point rubric with band guidance; trainer enters every score; total and category calculated automatically (and recalculated in the database); review-and-confirm before saving; saved scores are immutable |
| Feedback reports | Drafted automatically from the trainer's scores and notes when the interview is saved; trainer reads a preview and approves (optional wording edits or AI rewrite); evidence and fairness checks; approval adds the improvement plan to the action tracker |
| PDF reports | Downloadable for every assessment (student profile, Assessment History, Feedback Reports) and as a ZIP of all approved reports; organisation logo in the header; score breakdown, observations with evidence, improvement plan, reassessment recommendation, page numbers, draft marking |
| Progress tracking | Mock 1 vs 2 vs 3…, score trend, category-wise comparison and heatmap, repeated / resolved / new weaknesses, improvement action tracker, timeline |
| Settings | Profile, the fixed interview question set, rubric reference, AI status, data-privacy guidance |

Documentation: [Architecture](docs/ARCHITECTURE.md) · [Scoring rubric](docs/SCORING_RUBRIC.md) · [Question bank](docs/INTERVIEW_QUESTION_BANK.md) · [ML/DL question bank](docs/ML_DL_QUESTION_BANK.md) · [Data privacy](docs/DATA_PRIVACY.md) · [Troubleshooting](docs/TROUBLESHOOTING.md)

## Tech stack

Streamlit · Python 3.13 · Supabase (PostgreSQL, Auth, Storage) · OpenAI Responses API (optional) · PyMuPDF · python-docx · ReportLab · Plotly · pandas · Pydantic

---

## 1. Set up Supabase

1. Create a project at [supabase.com](https://supabase.com). Note the **Project URL** and the **anon / publishable key** (Project Settings → API). Do **not** use the service-role / secret key anywhere in this app.
2. Open **SQL Editor** and run these files from the `supabase/` folder, **in this order** (paste each file's contents and click *Run*):

   | Order | File | Creates |
   |---|---|---|
   | 1 | `schema.sql` | Tables, constraints, indexes, triggers, `create_assessment()` |
   | 2 | `policies.sql` | Row Level Security policies and grants |
   | 3 | `storage.sql` | Private `resumes` bucket (5 MB, PDF/DOCX only) and storage policies |
   | 4 | `seed.sql` | The 100-point rubric and 21 standard interview questions |

   All files are safe to re-run. **Set up before the ML/DL quiz was added?** Run `upgrade_ml_dl_quiz.sql` once (safe to re-run) — existing interviews keep their scores and show as HR score out of 100. Fresh installs don't need it.
3. **Disable public sign-ups:** in **Authentication** settings, turn off the option that allows new users to sign up.
4. **Create your first trainer:**
   - **Authentication → Users → Add user** → enter email and password, and tick *Auto Confirm User*.
   - In the SQL editor, link the user as an active trainer:

     ```sql
     insert into public.trainers (auth_user_id, full_name, email)
     select id, 'Trainer Full Name', email
     from auth.users
     where email = 'trainer@your-organisation.org';
     ```

   Repeat for each trainer. To revoke access later: `update public.trainers set is_active = false where email = '…';`
5. *(Optional)* Load fictional demo data (4 students, 6 assessments, actions) by running `supabase/demo_data.sql` **after** creating a trainer. Remove it later with:

   ```sql
   delete from public.students where email like '%@example.com';
   ```

## 2. Run locally

Requires Python 3.13 (tested) and Git.

```bash
git clone https://github.com/UnixManish2005/student-job-readiness-portal.git
cd student-job-readiness-portal

python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

cp .streamlit/secrets.toml.example .streamlit/secrets.toml   # Windows: copy …
# edit .streamlit/secrets.toml: SUPABASE_URL, SUPABASE_ANON_KEY, ORGANISATION_NAME, optional AI_PROVIDER + AI_API_KEY

streamlit run app.py
```

Open http://localhost:8501 and sign in with the trainer account. (A `.env` file based on `.env.example` also works instead of `secrets.toml`.)

### Configuration

| Key | Required | Description |
|---|---|---|
| `SUPABASE_URL` | Yes | `https://<project-ref>.supabase.co` |
| `SUPABASE_ANON_KEY` | Yes | Anon / publishable key. The app refuses to start with a service-role key. |
| `AI_PROVIDER` | No | `gemini` (Google, free tier), `groq` (free plan), `openai` (paid) or `none` |
| `AI_API_KEY` | No | Key for the chosen provider. Without it, every feature uses rule-based drafts (no AI). |
| `AI_MODEL` | No | Override the default model: `gemini-3.5-flash`, `openai/gpt-oss-120b` (Groq), `gpt-6.1-terra` (OpenAI) |
| `AI_TIMEOUT_SECONDS` | No | Default 60 |
| `ORGANISATION_NAME` | No | Shown on the login page and PDF reports |
| `ORGANISATION_LOGO` | No | Logo (PNG/JPG) for the login page, sidebar and every feedback PDF. Default `assets/organisation_logo.png`; replace that file to change the logo |
| `MAX_UPLOAD_MB` | No | Resume size limit, max 5 |

### Free AI options

AI is optional. To use it without paying:

* **Google Gemini (recommended):** create a key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey), then set `AI_PROVIDER = "gemini"` and `AI_API_KEY = "…"`. Note: Google states that content sent on the free tier may be used to improve its products. The app removes student names, emails and phone numbers first, but tell students AI assistance is used (see `docs/DATA_PRIVACY.md`).
* **Groq:** create a key at [console.groq.com/keys](https://console.groq.com/keys), then set `AI_PROVIDER = "groq"`. The free plan has low per-minute limits, so the app sends a shorter resume extract.

Free limits change over time; check the provider's own limits page. If a limit is reached, the app shows a message and you can carry on without AI. The older `OPENAI_API_KEY` / `OPENAI_MODEL` settings still work.

Sample resumes for trying the screening module are in `assets/sample_resumes/` (fictional people).

## 3. Using the portal (typical workflow)

1. **Students → Add student** (record consent).
2. Open the profile → **Resumes** → upload PDF/DOCX.
3. **Resume Screening** → review the automated checklist → optionally *Generate AI suggestions* → edit → **Approve review**.
4. **HR Mock Interview** → choose the student and link the approved resume review → **Start interview** → start the timer → ask the 8 fixed questions and take notes → **ML/DL quiz** tab: read the 10 questions aloud and tick the student's answers → **Scoring** tab: for each of the eight criteria enter the score and tick 1–3 observed statements (✓ went well / △ to improve; these become the report's evidence) → **Review and save** → confirm → **Save assessment**. The feedback report is drafted automatically.
5. **Feedback Reports** → read the drafted report → tick the confirmation → **Approve report** (this also adds the improvement plan to the student's action tracker) → **Download approved PDF**. Use *Edit the wording* only if something needs changing.
6. **Progress Tracking** → compare final, HR and ML/DL scores across mock interviews; update action status with completion evidence.

## 4. Tests

```bash
pip install -r requirements-dev.txt
pytest                       # unit tests + end-to-end UI tests (Streamlit AppTest with an in-memory Supabase fake)
flake8 app.py src components views config scripts tests
```

Database permission tests run the real SQL (schema, RLS policies, `create_assessment`) against a **local** PostgreSQL 15+ server with a small stub of Supabase's `auth`/`storage` schemas:

```bash
TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/postgres pytest tests/db -v
```

They create and drop a temporary database `jrp_permissions_test`. Never point `TEST_DATABASE_URL` at your Supabase project. The GitHub Actions workflow in `.github/workflows/tests.yml` runs everything (including the database tests) on each push.

| Area | Tests |
|---|---|
| Score calculation, criterion bounds, readiness boundaries (54/55, 69/70, 84/85) | `tests/test_scoring.py` |
| File validation, PDF and DOCX parsing, sections, checklist, ATS, dates, AI quote verification | `tests/test_resume.py` |
| Feedback generation, evidence linking, fairness checks, AI draft verification | `tests/test_feedback.py` |
| PDF content, page numbers, draft marking, escaping | `tests/test_reports.py` |
| Progress tracking and dashboard metrics | `tests/test_progress.py` |
| Interview payloads, drafts, validation, key detection, PII redaction | `tests/test_interview_and_validation.py` |
| SQL ↔ Python consistency, RLS on every table, no secrets committed | `tests/test_seed_consistency.py` |
| Login gate, every page, add student, full interview → report → approval → PDF → actions, drafts, resume upload and screening | `tests/test_app_ui.py` |
| Anon / non-trainer / inactive trainer access, server-side totals, immutability, ownership, storage | `tests/db/test_database_permissions.py` |

The UI tests use an in-memory fake of the Supabase client; RLS is verified separately in `tests/db`. Before going live, also run the manual checklist below against your real Supabase project.

### Manual verification checklist (real Supabase project)

- [ ] Signing in with a user who is **not** in `trainers` shows "not authorised".
- [ ] Signing out returns to the login page; the browser back button does not show data.
- [ ] Add a student; duplicate email is rejected.
- [ ] Upload a PDF and a DOCX resume; a `.txt` file and a >5 MB file are rejected.
- [ ] Resume screening shows the checklist; approve a review.
- [ ] Save an assessment; the total and category match the rubric; the assessment cannot be edited.
- [ ] After saving an interview, its report is already drafted; approve it and download the PDF; check page numbers and that the draft PDF says DRAFT.
- [ ] Approval adds the improvement plan to actions; mark one complete with evidence; see it in Progress Tracking.
- [ ] Run a second mock interview for the same student; it appears as Mock 2 with comparisons.
- [ ] In Supabase Storage, the `resumes` bucket is private (no public URL works).

## 5. Put it on GitHub

```bash
git init
git add .
git commit -m "Initial commit: Student Job Readiness Assessment Portal"
git branch -M main
git remote add origin https://github.com/UnixManish2005/student-job-readiness-portal.git
git push -u origin main
```

Create the empty repository on GitHub first (no README, so the push does not conflict). Before pushing, confirm `git status` does **not** list `.streamlit/secrets.toml` or `.env` — both are in `.gitignore`. A private repository is recommended for an organisation's internal tool.

## 6. Deploy on Streamlit Community Cloud

1. Sign in at [share.streamlit.io](https://share.streamlit.io) with GitHub and create a new app from your GitHub repository.
2. Select the repository, branch `main`, and main file `app.py`.
3. In the advanced settings, choose the Python version (3.13 is the tested version; the pinned pandas release needs 3.11 or newer) and paste your secrets in TOML format (same keys as `.streamlit/secrets.toml.example`).
4. Deploy. The first build installs `requirements.txt`.
5. In Supabase, keep sign-ups disabled. Optionally restrict who can view the app in Streamlit's sharing settings as an extra layer.

### Updating the application

```bash
git pull                       # get the latest code
# make changes, then:
pytest && flake8 app.py src components views config scripts tests
git add -A && git commit -m "Describe the change"
git push                       # Streamlit Cloud redeploys automatically
```

* **Changing ML/DL questions:** edit `src/technical_bank.py` (each question needs 4 different options and exactly one correct answer; keep the list at 15 or update the tests), run `pytest tests/test_technical.py` and `python scripts/generate_docs.py`, then push. Keep the repository private: the question docs contain the answers.
* **Changing the 8 interview questions:** edit `CORE_QUESTION_TEXTS` in `src/question_bank.py` (each must be one of the standard questions in that file), run `python scripts/generate_docs.py`, commit and push.
* **Changing the rubric or standard questions:** edit `src/scoring.py` or `src/question_bank.py`, run `python scripts/generate_seed.py` and `python scripts/generate_docs.py`, commit, and re-run `supabase/seed.sql` in the SQL editor. Rubric changes affect future assessments only; saved assessments keep their original evidence rows.
* **Database changes:** add a new SQL migration file and run it in the SQL editor; keep `schema.sql` updated for fresh installs.
* **Secrets:** update them in the Streamlit Cloud app settings; the app restarts automatically.

## 7. Security and privacy summary

* Supabase Auth + RLS on every table; anonymous users have no access; only active trainers see data.
* Scores are created only through `create_assessment()`, which validates them and calculates the total server-side; saved assessments are immutable.
* Private resume bucket, random object names, file type/size/signature checks, macro documents rejected.
* No hard-coded credentials; the app refuses a service-role key; secrets in Streamlit secrets or env.
* AI is optional, receives redacted text, runs with `store=false`, never changes scores, and its output is a draft until a trainer approves it.
* See [docs/DATA_PRIVACY.md](docs/DATA_PRIVACY.md) for consent, retention, deletion requests and backups.

## 8. Known limitations

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#known-limitations). In short: no OCR for scanned resumes; heuristic section detection; basic (non-AI) grammar checks; organisation-wide data sharing among trainers; AI quality depends on the configured model.

## Troubleshooting

See [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md).
