# Data Privacy, Consent and Retention

This guidance supports responsible use of the portal. It is not legal advice; check your organisation's obligations under applicable law (in India, the Digital Personal Data Protection Act, 2023) and your institution's policies.

## What the portal stores

| Data | Why | Where |
|---|---|---|
| Name, email, optional phone, college, course, graduation year, target role | Identify the student and tailor feedback | `students` table |
| Resume file and extracted text | Resume screening | Private `resumes` storage bucket and `resumes` table |
| Interview notes, scores, evidence, feedback reports, improvement actions | Training and progress tracking | Assessment tables |

The portal deliberately does **not** collect date of birth, address, gender, caste, religion, health, family or financial information. The resume checker even suggests removing such details from resumes.

## Consent

- Before adding a student, explain what will be stored, why, who can see it (your organisation's trainers only), how long it is kept, and how to ask for deletion.
- The student form requires the trainer to confirm consent; the date is recorded automatically.
- If AI assistance is enabled, tell students that anonymised resume text and interview notes may be processed by an AI service (Google Gemini, Groq or OpenAI, depending on `AI_PROVIDER`) to draft suggestions. Names, emails and phone numbers are removed before sending.
- **Free tiers:** Google states that content sent on the Gemini free tier may be used to improve its products. If that is not acceptable for your students, use a paid tier, another provider, or leave AI switched off — the portal works fully without it. With OpenAI, requests are sent with storage disabled (`store=false`).
- If a student does not consent to AI processing, simply do not click the AI buttons for that student — every feature works without AI.

## Access control

- Only active trainers listed in the `trainers` table can sign in and see data (enforced by Row Level Security in the database, not just the app).
- Public sign-up must be disabled in Supabase (in the Authentication settings, turn off the option that allows new users to sign up). Even if it were left on, a new user would see no data, because they would not be in the `trainers` table.
- Resume files are in a private bucket — there are no public links.
- To remove a trainer's access, set `is_active = false` on their `trainers` row (and optionally delete their Supabase user).

## Retention (suggested policy)

| Data | Suggested retention |
|---|---|
| Resume files | Until the student completes the programme + 6 months, or earlier on request |
| Assessments, reports, actions | Duration of the programme + 12 months for placement follow-up |
| Interview drafts | Discarded automatically when the assessment is saved; delete stale drafts monthly |

Review the student list every quarter and delete records that are past the retention period.

## Deletion requests

- **Delete one resume:** Students → profile → Resumes → Delete. The file and its screening reviews are removed.
- **Delete everything about a student:** Students → profile → Delete (type the student ID to confirm). This removes the profile, resume files, reviews, assessments, reports and actions.
- Record the date of the request and the deletion in your organisation's own request log (do not keep the deleted data).
- Note: Supabase backups may retain deleted data until the backup expires (see below).

## Backups

- Backup options depend on your Supabase plan. Check your project's **Database → Backups** page to see what is included, and do not assume automatic backups exist until you have confirmed them there.
- For a manual backup, use `pg_dump` with the database connection string from **Project Settings → Database**, store the dump encrypted (for example in an encrypted drive with restricted access), and delete old dumps according to the retention policy.
- Resume files are not included in database dumps. If needed, download them with an administrator account and store them with the same protections.
- Never store backups or exported CSV files in the GitHub repository (`.gitignore` excludes `*.csv` by default).

## Secrets

- Only the Supabase **anon / publishable** key is used by the app. The app refuses to start if a service-role key is configured.
- Keep secrets in `.streamlit/secrets.toml` (local) or the Streamlit Cloud Secrets panel — never in code or Git.
- Rotate the OpenAI and Supabase keys if they are ever exposed.

## Fairness

The portal assesses HR and job-readiness only. Trainers must not assess accent, caste, religion, gender, disability, age, appearance or socioeconomic background; must not treat nervousness as incompetence or hesitation as dishonesty; and must record specific evidence for every observation. Feedback reports are checked for language about these topics before approval.
