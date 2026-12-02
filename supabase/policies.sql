-- =============================================================================
-- Row Level Security and grants.
-- Model: the portal is for trainers only. Every policy requires an
-- authenticated Supabase user who is listed as an ACTIVE trainer.
-- The anon role gets no access to any table or function.
-- Run after schema.sql.
-- =============================================================================

-- Enable RLS on every table -----------------------------------------------------
alter table public.trainers             enable row level security;
alter table public.students             enable row level security;
alter table public.resumes              enable row level security;
alter table public.resume_reviews       enable row level security;
alter table public.rubric_criteria      enable row level security;
alter table public.interview_questions  enable row level security;
alter table public.assessments          enable row level security;
alter table public.assessment_evidence  enable row level security;
alter table public.assessment_answers   enable row level security;
alter table public.feedback_reports     enable row level security;
alter table public.improvement_actions  enable row level security;
alter table public.assessment_drafts    enable row level security;

-- Remove anonymous access completely --------------------------------------------
revoke all on all tables    in schema public from anon;
revoke all on all sequences in schema public from anon;
revoke all on all functions in schema public from anon;
revoke execute on all functions in schema public from public;

-- Authenticated users need table privileges; RLS then restricts rows.
grant select, insert, update, delete on all tables in schema public to authenticated;
grant usage, select on sequence public.student_code_seq to authenticated;

-- Immutable / server-controlled tables: no direct writes from the app.
revoke insert, update, delete on public.rubric_criteria     from authenticated;
revoke insert, update         on public.assessments         from authenticated;
revoke insert, update, delete on public.assessment_evidence from authenticated;
revoke insert, update, delete on public.assessment_answers  from authenticated;
revoke update                 on public.resumes             from authenticated;

-- Trainers: may read colleagues, may only change their own display name.
revoke insert, update, delete on public.trainers from authenticated;
grant update (full_name) on public.trainers to authenticated;

-- Functions callable by signed-in users.
grant execute on function public.current_trainer_id()          to authenticated;
grant execute on function public.is_trainer()                  to authenticated;
grant execute on function public.readiness_category_for(integer) to authenticated;
grant execute on function public.create_assessment(jsonb)      to authenticated;
-- set_updated_at runs as a trigger and needs no execute grant for callers.

-- Helper macro pattern: drop-then-create so the script can be re-run. -----------

-- trainers
drop policy if exists trainers_select on public.trainers;
create policy trainers_select on public.trainers
  for select to authenticated using (public.is_trainer());
drop policy if exists trainers_update_self on public.trainers;
create policy trainers_update_self on public.trainers
  for update to authenticated
  using (auth_user_id = auth.uid() and public.is_trainer())
  with check (auth_user_id = auth.uid());

-- students (shared across the organisation's trainers)
drop policy if exists students_select on public.students;
create policy students_select on public.students
  for select to authenticated using (public.is_trainer());
drop policy if exists students_insert on public.students;
create policy students_insert on public.students
  for insert to authenticated with check (public.is_trainer());
drop policy if exists students_update on public.students;
create policy students_update on public.students
  for update to authenticated using (public.is_trainer()) with check (public.is_trainer());
drop policy if exists students_delete on public.students;
create policy students_delete on public.students
  for delete to authenticated using (public.is_trainer());

-- resumes
drop policy if exists resumes_select on public.resumes;
create policy resumes_select on public.resumes
  for select to authenticated using (public.is_trainer());
drop policy if exists resumes_insert on public.resumes;
create policy resumes_insert on public.resumes
  for insert to authenticated with check (public.is_trainer());
drop policy if exists resumes_delete on public.resumes;
create policy resumes_delete on public.resumes
  for delete to authenticated using (public.is_trainer());

-- resume_reviews
drop policy if exists resume_reviews_select on public.resume_reviews;
create policy resume_reviews_select on public.resume_reviews
  for select to authenticated using (public.is_trainer());
drop policy if exists resume_reviews_insert on public.resume_reviews;
create policy resume_reviews_insert on public.resume_reviews
  for insert to authenticated with check (public.is_trainer());
drop policy if exists resume_reviews_update on public.resume_reviews;
create policy resume_reviews_update on public.resume_reviews
  for update to authenticated using (public.is_trainer()) with check (public.is_trainer());
drop policy if exists resume_reviews_delete on public.resume_reviews;
create policy resume_reviews_delete on public.resume_reviews
  for delete to authenticated using (public.is_trainer());

-- rubric_criteria (read-only)
drop policy if exists rubric_select on public.rubric_criteria;
create policy rubric_select on public.rubric_criteria
  for select to authenticated using (public.is_trainer());

-- interview_questions: standard questions are read-only; trainers may add and
-- deactivate CUSTOM questions only (keeps standard questions consistent).
drop policy if exists questions_select on public.interview_questions;
create policy questions_select on public.interview_questions
  for select to authenticated using (public.is_trainer());
drop policy if exists questions_insert_custom on public.interview_questions;
create policy questions_insert_custom on public.interview_questions
  for insert to authenticated
  with check (public.is_trainer() and is_custom and created_by = public.current_trainer_id());
drop policy if exists questions_update_custom on public.interview_questions;
create policy questions_update_custom on public.interview_questions
  for update to authenticated
  using (public.is_trainer() and is_custom)
  with check (public.is_trainer() and is_custom);

-- assessments: read for all trainers; created only via create_assessment();
-- never updated; deletable only by the trainer who conducted it.
drop policy if exists assessments_select on public.assessments;
create policy assessments_select on public.assessments
  for select to authenticated using (public.is_trainer());
drop policy if exists assessments_delete_own on public.assessments;
create policy assessments_delete_own on public.assessments
  for delete to authenticated using (trainer_id = public.current_trainer_id());

drop policy if exists evidence_select on public.assessment_evidence;
create policy evidence_select on public.assessment_evidence
  for select to authenticated using (public.is_trainer());

drop policy if exists answers_select on public.assessment_answers;
create policy answers_select on public.assessment_answers
  for select to authenticated using (public.is_trainer());

-- feedback_reports
drop policy if exists reports_select on public.feedback_reports;
create policy reports_select on public.feedback_reports
  for select to authenticated using (public.is_trainer());
drop policy if exists reports_insert on public.feedback_reports;
create policy reports_insert on public.feedback_reports
  for insert to authenticated with check (public.is_trainer());
drop policy if exists reports_update on public.feedback_reports;
create policy reports_update on public.feedback_reports
  for update to authenticated using (public.is_trainer()) with check (public.is_trainer());
drop policy if exists reports_delete on public.feedback_reports;
create policy reports_delete on public.feedback_reports
  for delete to authenticated using (public.is_trainer());

-- improvement_actions
drop policy if exists actions_select on public.improvement_actions;
create policy actions_select on public.improvement_actions
  for select to authenticated using (public.is_trainer());
drop policy if exists actions_insert on public.improvement_actions;
create policy actions_insert on public.improvement_actions
  for insert to authenticated with check (public.is_trainer());
drop policy if exists actions_update on public.improvement_actions;
create policy actions_update on public.improvement_actions
  for update to authenticated using (public.is_trainer()) with check (public.is_trainer());
drop policy if exists actions_delete on public.improvement_actions;
create policy actions_delete on public.improvement_actions
  for delete to authenticated using (public.is_trainer());

-- assessment_drafts: private to the owning trainer
drop policy if exists drafts_owner on public.assessment_drafts;
create policy drafts_owner on public.assessment_drafts
  for all to authenticated
  using (trainer_id = public.current_trainer_id())
  with check (trainer_id = public.current_trainer_id());
