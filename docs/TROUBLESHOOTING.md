# Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| "Missing configuration: SUPABASE_URL, SUPABASE_ANON_KEY" | Secrets not set | Create `.streamlit/secrets.toml` from the example (local) or add Secrets in Streamlit Cloud, then restart. |
| "SUPABASE_ANON_KEY contains a service-role/secret key" | Wrong key pasted | Use the **anon / publishable** key from Supabase Project Settings → API. Rotate the secret key if it was exposed anywhere. |
| "Incorrect email or password" for a valid user | Typo, or the user does not exist in this project | Check Authentication → Users in the same Supabase project the app points to. Reset the password there. |
| "This account's email address has not been confirmed" | User created without auto-confirm | In Authentication → Users, confirm the user (or re-create with "Auto Confirm User"). |
| "Your account is not authorised to use this portal" | No active `trainers` row | Run the trainer insert SQL from the README; check `is_active = true`. |
| Pages load but show no students, or "You do not have permission" | `policies.sql` not run, or trainer inactive | Run `supabase/policies.sql`; verify with `select public.is_trainer();` while signed in (or check the trainers row). |
| "Could not save the assessment… function create_assessment does not exist" | `schema.sql` not run (or run in a different project) | Run `schema.sql` then `policies.sql` in the SQL editor. |
| "Rubric misconfigured: active criteria total 0" | `seed.sql` not run | Run `supabase/seed.sql`. |
| Question bank warning "using the built-in standard questions" | `seed.sql` not run | Run `supabase/seed.sql`. Interviews still work, but question links are not stored. |
| Resume upload fails with a permission or bucket error | `storage.sql` not run | Run `supabase/storage.sql`; check the `resumes` bucket exists and is private. |
| "Only PDF (.pdf) and Word (.docx) resumes are accepted" | `.doc`, image or other format | Ask the student for a PDF or DOCX. Old `.doc` files can be re-saved as `.docx`. |
| "Little or no text could be extracted" | Scanned / image-only PDF | Ask for a text-based PDF. The warning itself is useful feedback (ATS cannot read image resumes). |
| "The OpenAI API key was rejected" | Invalid or revoked key | Update `OPENAI_API_KEY`; restart the app. |
| "The OpenAI model … is not available" | Model name not available to your account | Set `OPENAI_MODEL` to a model listed in your OpenAI dashboard. |
| "The AI service is busy or over quota" | Rate limit / billing | Wait and retry, or continue with "Draft from my notes" (no AI needed). |
| "Your session expired. Please sign in again." | Refresh token expired or revoked | Sign in again. Unsaved interview notes are kept only if you clicked **Save draft**. |
| Approve button disabled in Feedback Reports | Missing evidence, `[VERIFY]` evidence, or the review checkbox not ticked | Fix the items listed under "Checks before approval". |
| PDF says "DRAFT" | Report not approved | Approve the report, then download again. |
| Streamlit Cloud build fails installing packages | Python version mismatch | In the app's advanced settings choose Python 3.13 (the tested version) and redeploy. |
| `pytest tests/db` is skipped | `TEST_DATABASE_URL` not set | Point it at a **local** PostgreSQL server (never your Supabase project). |

## Useful SQL checks (Supabase SQL editor)

```sql
-- Is the rubric seeded and correct?
select sum(max_score) from public.rubric_criteria where is_active;          -- expect 100

-- Trainers and status
select full_name, email, is_active from public.trainers;

-- RLS enabled on every app table?
select relname, relrowsecurity from pg_class
where relnamespace = 'public'::regnamespace and relkind = 'r' order by 1;

-- Storage bucket is private?
select id, public, file_size_limit from storage.buckets where id = 'resumes';
```
