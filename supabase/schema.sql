-- =============================================================================
-- Student Job Readiness Assessment Portal — database schema
-- Run order in the Supabase SQL editor:
--   1. schema.sql   (this file: tables, constraints, indexes, functions)
--   2. policies.sql (Row Level Security + grants)
--   3. storage.sql  (private resume bucket + storage policies)
--   4. seed.sql     (rubric criteria + standard interview questions)
--   5. demo_data.sql (OPTIONAL fictional demo data, after creating a trainer)
-- The script is idempotent where practical (IF NOT EXISTS / OR REPLACE).
-- =============================================================================

create extension if not exists pgcrypto;  -- gen_random_uuid()

-- -----------------------------------------------------------------------------
-- Shared helpers
-- -----------------------------------------------------------------------------
create or replace function public.set_updated_at()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

-- Readiness category from a total score. IMMUTABLE so it can be used in a
-- CHECK constraint. Must match src/scoring.py::readiness_category.
create or replace function public.readiness_category_for(p_total integer)
returns text
language sql
immutable
set search_path = ''
as $$
  select case
    when p_total >= 85 then 'A'
    when p_total >= 70 then 'B'
    when p_total >= 55 then 'C'
    else 'D'
  end;
$$;

-- -----------------------------------------------------------------------------
-- trainers: only people listed here (and active) can use the portal.
-- Rows are created by an administrator in the SQL editor — never from the app.
-- -----------------------------------------------------------------------------
create table if not exists public.trainers (
  trainer_id   uuid primary key default gen_random_uuid(),
  auth_user_id uuid not null unique references auth.users (id) on delete cascade,
  full_name    text not null check (char_length(btrim(full_name)) between 2 and 120),
  email        text not null check (email ~* '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
  is_active    boolean not null default true,
  created_at   timestamptz not null default now()
);
create unique index if not exists trainers_email_key on public.trainers (lower(email));

-- -----------------------------------------------------------------------------
-- Trainer lookup helpers used by RLS policies and RPCs.
-- SECURITY DEFINER so policies can read trainers without recursive RLS.
-- -----------------------------------------------------------------------------
create or replace function public.current_trainer_id()
returns uuid
language sql
stable
security definer
set search_path = ''
as $$
  select t.trainer_id
  from public.trainers t
  where t.auth_user_id = auth.uid()
    and t.is_active
  limit 1;
$$;

create or replace function public.is_trainer()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select public.current_trainer_id() is not null;
$$;

-- -----------------------------------------------------------------------------
-- students: minimal personal data only (no DOB, address, gender, caste, etc.)
-- -----------------------------------------------------------------------------
create sequence if not exists public.student_code_seq start 1;

create table if not exists public.students (
  student_id       uuid primary key default gen_random_uuid(),
  student_code     text not null unique
                   default ('STU-' || lpad(nextval('public.student_code_seq')::text, 5, '0')),
  full_name        text not null check (char_length(btrim(full_name)) between 2 and 120),
  email            text not null check (email ~* '^[^@\s]+@[^@\s]+\.[^@\s]+$'),
  phone            text check (phone is null or phone ~ '^\+?[0-9][0-9 ()-]{6,19}$'),
  college          text not null check (char_length(btrim(college)) between 2 and 200),
  course           text not null check (char_length(btrim(course)) between 2 and 120),
  graduation_year  integer not null check (graduation_year between 2000 and 2100),
  target_role      text not null check (target_role in (
                     'AI/ML Engineer', 'Data Scientist', 'Data Analyst', 'Python Developer',
                     'Software Developer', 'IT Support / IT Associate', 'Other Entry-Level IT Role')),
  consent_recorded boolean not null default false,
  consent_date     date,
  notes            text check (notes is null or char_length(notes) <= 1000),
  created_by       uuid references public.trainers (trainer_id) on delete set null,
  created_at       timestamptz not null default now(),
  updated_at       timestamptz not null default now(),
  constraint students_consent_date_chk check (not consent_recorded or consent_date is not null)
);
create unique index if not exists students_email_key on public.students (lower(email));
create index if not exists students_target_role_idx on public.students (target_role);
create index if not exists students_created_at_idx on public.students (created_at desc);
create index if not exists students_name_idx on public.students (lower(full_name));

drop trigger if exists students_set_updated_at on public.students;
create trigger students_set_updated_at before update on public.students
  for each row execute function public.set_updated_at();

-- -----------------------------------------------------------------------------
-- resumes: metadata + extracted text; the file itself lives in the private
-- 'resumes' storage bucket at storage_path = '<student_id>/<uuid>.<ext>'.
-- -----------------------------------------------------------------------------
create table if not exists public.resumes (
  resume_id        uuid primary key default gen_random_uuid(),
  student_id       uuid not null references public.students (student_id) on delete cascade,
  file_name        text not null check (char_length(file_name) between 1 and 255),
  storage_path     text not null unique check (char_length(storage_path) between 5 and 300),
  mime_type        text not null check (mime_type in (
                     'application/pdf',
                     'application/vnd.openxmlformats-officedocument.wordprocessingml.document')),
  file_size_bytes  integer not null check (file_size_bytes > 0 and file_size_bytes <= 10485760),
  page_count       integer check (page_count is null or page_count >= 0),
  extracted_text   text check (extracted_text is null or char_length(extracted_text) <= 100000),
  uploaded_by      uuid references public.trainers (trainer_id) on delete set null,
  uploaded_at      timestamptz not null default now()
);
create index if not exists resumes_student_idx on public.resumes (student_id, uploaded_at desc);

-- -----------------------------------------------------------------------------
-- resume_reviews: rule-based checklist + AI draft + trainer-approved final.
-- -----------------------------------------------------------------------------
create table if not exists public.resume_reviews (
  review_id     uuid primary key default gen_random_uuid(),
  resume_id     uuid not null references public.resumes (resume_id) on delete cascade,
  student_id    uuid not null references public.students (student_id) on delete cascade,
  target_role   text not null,
  checklist     jsonb not null default '[]'::jsonb,
  ai_draft      jsonb,
  ai_model      text,
  final_review  jsonb not null default '{}'::jsonb,
  status        text not null default 'draft' check (status in ('draft', 'approved')),
  reviewed_by   uuid references public.trainers (trainer_id) on delete set null,
  approved_at   timestamptz,
  created_at    timestamptz not null default now(),
  updated_at    timestamptz not null default now(),
  constraint resume_reviews_approved_chk check (status <> 'approved' or approved_at is not null)
);
create index if not exists resume_reviews_student_idx on public.resume_reviews (student_id, created_at desc);
create index if not exists resume_reviews_resume_idx on public.resume_reviews (resume_id);

drop trigger if exists resume_reviews_set_updated_at on public.resume_reviews;
create trigger resume_reviews_set_updated_at before update on public.resume_reviews
  for each row execute function public.set_updated_at();

-- -----------------------------------------------------------------------------
-- rubric_criteria: the 100-point rubric (seeded; read-only for trainers).
-- -----------------------------------------------------------------------------
create table if not exists public.rubric_criteria (
  criterion_key  text primary key check (criterion_key ~ '^[a-z_]{3,40}$'),
  name           text not null,
  max_score      integer not null check (max_score > 0 and max_score <= 100),
  description    text not null,
  guidance       jsonb not null default '{}'::jsonb,
  display_order  integer not null unique,
  is_active      boolean not null default true
);

-- -----------------------------------------------------------------------------
-- interview_questions: standard (seeded) + trainer-added custom questions.
-- -----------------------------------------------------------------------------
create table if not exists public.interview_questions (
  question_id      uuid primary key default gen_random_uuid(),
  category         text not null check (category in
                     ('introduction', 'resume', 'behavioural', 'situational', 'hr', 'closing')),
  question_text    text not null check (char_length(btrim(question_text)) between 5 and 500),
  guidance         text check (guidance is null or char_length(guidance) <= 1000),
  criterion_key    text references public.rubric_criteria (criterion_key),
  star_applicable  boolean not null default false,
  is_custom        boolean not null default false,
  is_active        boolean not null default true,
  display_order    integer not null default 1000,
  created_by       uuid references public.trainers (trainer_id) on delete set null,
  created_at       timestamptz not null default now()
);
create unique index if not exists interview_questions_text_key
  on public.interview_questions (category, lower(btrim(question_text)));
create index if not exists interview_questions_active_idx
  on public.interview_questions (is_active, category, display_order);

-- -----------------------------------------------------------------------------
-- assessments: one row per mock interview. Scores are immutable once saved:
-- there is no UPDATE policy, and rows are only created through
-- public.create_assessment(), which calculates the total server-side.
-- -----------------------------------------------------------------------------
create table if not exists public.assessments (
  assessment_id       uuid primary key default gen_random_uuid(),
  student_id          uuid not null references public.students (student_id) on delete cascade,
  trainer_id          uuid not null references public.trainers (trainer_id) on delete restrict,
  resume_review_id    uuid references public.resume_reviews (review_id) on delete set null,
  attempt_number      integer not null check (attempt_number >= 1),
  assessment_date     date not null default current_date,
  target_role         text not null check (target_role in (
                        'AI/ML Engineer', 'Data Scientist', 'Data Analyst', 'Python Developer',
                        'Software Developer', 'IT Support / IT Associate', 'Other Entry-Level IT Role')),
  duration_minutes    integer check (duration_minutes is null or duration_minutes between 1 and 180),
  total_score         integer not null check (total_score between 0 and 100),   -- HR interview score
  quiz_correct        integer,                                                   -- ML/DL quiz marks
  quiz_total          integer,
  quiz_responses      jsonb not null default '[]'::jsonb,
  -- Final score = HR score (out of 100) + one mark per correct ML/DL answer (normally out of 115).
  -- Calculated by the database; must match src/scoring.py::final_score / final_max.
  final_score         integer generated always as (total_score + coalesce(quiz_correct, 0)) stored,
  final_max           integer generated always as (100 + coalesce(quiz_total, 0)) stored,
  readiness_category  text not null check (readiness_category in ('A', 'B', 'C', 'D')),
  overall_notes       text check (overall_notes is null or char_length(overall_notes) <= 5000),
  technical_note      text check (technical_note is null or char_length(technical_note) <= 500),
  created_at          timestamptz not null default now(),
  constraint assessments_attempt_key unique (student_id, attempt_number),
  constraint assessments_quiz_pair check ((quiz_correct is null) = (quiz_total is null)),
  constraint assessments_quiz_range check (quiz_total is null or (quiz_total between 1 and 50
                                                                  and quiz_correct between 0 and quiz_total)),
  -- The readiness category is based on the HR interview score out of 100.
  constraint assessments_category_matches_total
    check (readiness_category = public.readiness_category_for(total_score))
);
create index if not exists assessments_student_idx on public.assessments (student_id, assessment_date desc);
create index if not exists assessments_trainer_idx on public.assessments (trainer_id);
create index if not exists assessments_created_idx on public.assessments (created_at desc);
create index if not exists assessments_category_idx on public.assessments (readiness_category);

-- -----------------------------------------------------------------------------
-- assessment_evidence: one row per rubric criterion per assessment.
-- -----------------------------------------------------------------------------
create table if not exists public.assessment_evidence (
  evidence_id         uuid primary key default gen_random_uuid(),
  assessment_id       uuid not null references public.assessments (assessment_id) on delete cascade,
  criterion_key       text not null references public.rubric_criteria (criterion_key),
  score               integer not null,
  maximum_score       integer not null check (maximum_score > 0),
  observation         text check (observation is null or char_length(observation) <= 3000),
  candidate_evidence  text check (candidate_evidence is null or char_length(candidate_evidence) <= 3000),
  constraint assessment_evidence_score_range check (score between 0 and maximum_score),
  constraint assessment_evidence_unique unique (assessment_id, criterion_key)
);
create index if not exists assessment_evidence_criterion_idx on public.assessment_evidence (criterion_key);

-- -----------------------------------------------------------------------------
-- assessment_answers: trainer notes per question asked (question text is
-- snapshotted so history stays accurate if a custom question changes).
-- -----------------------------------------------------------------------------
create table if not exists public.assessment_answers (
  answer_id                 uuid primary key default gen_random_uuid(),
  assessment_id             uuid not null references public.assessments (assessment_id) on delete cascade,
  question_id               uuid references public.interview_questions (question_id) on delete set null,
  question_category         text not null check (question_category in
                              ('introduction', 'resume', 'behavioural', 'situational', 'hr', 'closing')),
  question_text             text not null check (char_length(question_text) between 1 and 500),
  display_order             integer not null default 0,
  candidate_response_notes  text check (candidate_response_notes is null or char_length(candidate_response_notes) <= 3000),
  positive_observations     text check (positive_observations is null or char_length(positive_observations) <= 3000),
  improvement_observations  text check (improvement_observations is null or char_length(improvement_observations) <= 3000),
  follow_up_questions       text check (follow_up_questions is null or char_length(follow_up_questions) <= 3000),
  trainer_comments          text check (trainer_comments is null or char_length(trainer_comments) <= 3000),
  star_elements             text[] not null default '{}'::text[]
                              check (star_elements <@ array['situation', 'task', 'action', 'result']::text[])
);
create index if not exists assessment_answers_assessment_idx
  on public.assessment_answers (assessment_id, display_order);

-- -----------------------------------------------------------------------------
-- feedback_reports: one evidence-based report per assessment.
-- Draft until a trainer approves it. Scores are NOT stored here; the report
-- always reads scores from assessment_evidence, so AI text can never alter them.
-- -----------------------------------------------------------------------------
create table if not exists public.feedback_reports (
  report_id      uuid primary key default gen_random_uuid(),
  assessment_id  uuid not null unique references public.assessments (assessment_id) on delete cascade,
  content        jsonb not null,
  source         text not null check (source in ('template', 'ai_assisted', 'manual')),
  ai_model       text,
  status         text not null default 'draft' check (status in ('draft', 'approved')),
  approved_by    uuid references public.trainers (trainer_id) on delete set null,
  approved_at    timestamptz,
  created_by     uuid references public.trainers (trainer_id) on delete set null,
  created_at     timestamptz not null default now(),
  updated_at     timestamptz not null default now(),
  constraint feedback_reports_approval_chk
    check (status = 'draft' or (approved_at is not null and approved_by is not null))
);

drop trigger if exists feedback_reports_set_updated_at on public.feedback_reports;
create trigger feedback_reports_set_updated_at before update on public.feedback_reports
  for each row execute function public.set_updated_at();

-- -----------------------------------------------------------------------------
-- improvement_actions: actions agreed with the student, tracked over time.
-- -----------------------------------------------------------------------------
create table if not exists public.improvement_actions (
  action_id            uuid primary key default gen_random_uuid(),
  student_id           uuid not null references public.students (student_id) on delete cascade,
  assessment_id        uuid references public.assessments (assessment_id) on delete set null,
  criterion_key        text references public.rubric_criteria (criterion_key),
  action_description   text not null check (char_length(btrim(action_description)) between 5 and 1000),
  priority             text not null default 'medium' check (priority in ('high', 'medium', 'low')),
  due_date             date,
  completion_status    text not null default 'pending'
                         check (completion_status in ('pending', 'in_progress', 'completed')),
  completion_evidence  text check (completion_evidence is null or char_length(completion_evidence) <= 2000),
  completed_at         timestamptz,
  created_by           uuid references public.trainers (trainer_id) on delete set null,
  created_at           timestamptz not null default now(),
  updated_at           timestamptz not null default now(),
  constraint improvement_actions_completed_chk
    check (completion_status <> 'completed' or completed_at is not null)
);
create index if not exists improvement_actions_student_idx
  on public.improvement_actions (student_id, completion_status);
create index if not exists improvement_actions_assessment_idx on public.improvement_actions (assessment_id);

drop trigger if exists improvement_actions_set_updated_at on public.improvement_actions;
create trigger improvement_actions_set_updated_at before update on public.improvement_actions
  for each row execute function public.set_updated_at();

-- -----------------------------------------------------------------------------
-- assessment_drafts: in-progress interview notes so a browser refresh does not
-- lose a 20-minute interview. Private to the trainer who created them.
-- -----------------------------------------------------------------------------
create table if not exists public.assessment_drafts (
  draft_id    uuid primary key default gen_random_uuid(),
  trainer_id  uuid not null references public.trainers (trainer_id) on delete cascade,
  student_id  uuid not null references public.students (student_id) on delete cascade,
  payload     jsonb not null,
  updated_at  timestamptz not null default now(),
  constraint assessment_drafts_unique unique (trainer_id, student_id),
  constraint assessment_drafts_size_chk check (pg_column_size(payload) <= 500000)
);

drop trigger if exists assessment_drafts_set_updated_at on public.assessment_drafts;
create trigger assessment_drafts_set_updated_at before update on public.assessment_drafts
  for each row execute function public.set_updated_at();

-- -----------------------------------------------------------------------------
-- create_assessment(payload): the ONLY way to create an assessment.
-- * Optional "quiz_responses" (the 15 ML/DL questions) are counted server-side;
--   final score = HR total + correct answers (calculated by generated columns).
--   The readiness category always comes from the HR total out of 100.
-- * Caller must be an active trainer.
-- * Every active rubric criterion must be scored exactly once, as a whole
--   number between 0 and its maximum (looked up from rubric_criteria).
-- * Total and readiness category are calculated here, not trusted from the client.
-- * Assessment, evidence and answers are written in one transaction.
-- * The attempt number increments per student (Mock Interview 1, 2, 3, …).
--
-- payload = {
--   "student_id": uuid, "assessment_date": "YYYY-MM-DD", "target_role": text,
--   "duration_minutes": int|null, "overall_notes": text, "technical_note": text,
--   "resume_review_id": uuid|null,
--   "scores":  [{"criterion_key", "score", "observation", "candidate_evidence"}, …],
--   "answers": [{"question_id", "question_category", "question_text", "display_order",
--                "candidate_response_notes", "positive_observations",
--                "improvement_observations", "follow_up_questions",
--                "trainer_comments", "star_elements": [..]}, …]
-- }
-- -----------------------------------------------------------------------------
create or replace function public.create_assessment(p_payload jsonb)
returns uuid
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_trainer_id     uuid := public.current_trainer_id();
  v_student_id     uuid;
  v_date           date;
  v_role           text;
  v_assessment_id  uuid;
  v_attempt        integer;
  v_total          integer := 0;
  v_expected       integer;
  v_seen           integer := 0;
  v_rubric_total   integer;
  v_item           jsonb;
  v_key            text;
  v_raw            numeric;
  v_max            integer;
  v_review_id      uuid;
  v_quiz_total     integer;
  v_quiz_correct   integer;
begin
  if v_trainer_id is null then
    raise exception 'Not authorised: an active trainer account is required'
      using errcode = '42501';
  end if;

  if p_payload is null or jsonb_typeof(p_payload) <> 'object' then
    raise exception 'Assessment payload must be a JSON object' using errcode = '22023';
  end if;

  v_student_id := (p_payload ->> 'student_id')::uuid;
  if v_student_id is null
     or not exists (select 1 from public.students s where s.student_id = v_student_id) then
    raise exception 'Student not found' using errcode = '23503';
  end if;

  v_date := coalesce((p_payload ->> 'assessment_date')::date, current_date);
  if v_date > current_date + 1 or v_date < date '2020-01-01' then
    raise exception 'Assessment date % is not valid', v_date using errcode = '22023';
  end if;

  v_role := coalesce(nullif(btrim(p_payload ->> 'target_role'), ''),
                     (select s.target_role from public.students s where s.student_id = v_student_id));

  v_review_id := nullif(p_payload ->> 'resume_review_id', '')::uuid;
  if v_review_id is not null and not exists (
       select 1 from public.resume_reviews r
       where r.review_id = v_review_id and r.student_id = v_student_id) then
    raise exception 'Resume review does not belong to this student' using errcode = '22023';
  end if;

  select coalesce(sum(rc.max_score), 0), count(*)
    into v_rubric_total, v_expected
  from public.rubric_criteria rc
  where rc.is_active;
  if v_rubric_total <> 100 then
    raise exception 'Rubric misconfigured: active criteria total % (expected 100)', v_rubric_total;
  end if;

  if jsonb_typeof(p_payload -> 'scores') <> 'array' then
    raise exception 'scores must be an array' using errcode = '22023';
  end if;

  -- Validate every score before writing anything.
  for v_item in select * from jsonb_array_elements(p_payload -> 'scores') loop
    v_key := v_item ->> 'criterion_key';
    select rc.max_score into v_max
    from public.rubric_criteria rc
    where rc.criterion_key = v_key and rc.is_active;
    if v_max is null then
      raise exception 'Unknown rubric criterion: %', v_key using errcode = '22023';
    end if;
    if jsonb_typeof(v_item -> 'score') <> 'number' then
      raise exception 'Score for % must be a number', v_key using errcode = '22023';
    end if;
    v_raw := (v_item ->> 'score')::numeric;
    if v_raw <> trunc(v_raw) then
      raise exception 'Score for % must be a whole number', v_key using errcode = '22023';
    end if;
    if v_raw < 0 or v_raw > v_max then
      raise exception 'Score for % must be between 0 and %', v_key, v_max using errcode = '22023';
    end if;
    v_total := v_total + v_raw::integer;
    v_seen := v_seen + 1;
  end loop;

  if v_seen <> v_expected
     or (select count(distinct e ->> 'criterion_key')
         from jsonb_array_elements(p_payload -> 'scores') e) <> v_expected then
    raise exception 'Every rubric criterion must be scored exactly once (% expected, % received)',
      v_expected, v_seen using errcode = '22023';
  end if;

  -- ML/DL quiz (optional for older clients): count answers marked correct.
  if jsonb_typeof(p_payload -> 'quiz_responses') = 'array'
     and jsonb_array_length(p_payload -> 'quiz_responses') > 0 then
    v_quiz_total := jsonb_array_length(p_payload -> 'quiz_responses');
    if v_quiz_total > 50 then
      raise exception 'The quiz can have at most 50 questions' using errcode = '22023';
    end if;
    select count(*) into v_quiz_correct
    from jsonb_array_elements(p_payload -> 'quiz_responses') q
    where coalesce((q ->> 'is_correct')::boolean, false);
  end if;

  -- Serialise attempt numbering per student.
  perform pg_advisory_xact_lock(hashtext(v_student_id::text));
  select coalesce(max(a.attempt_number), 0) + 1 into v_attempt
  from public.assessments a
  where a.student_id = v_student_id;

  insert into public.assessments (
    student_id, trainer_id, resume_review_id, attempt_number, assessment_date, target_role,
    duration_minutes, total_score, quiz_correct, quiz_total, quiz_responses, readiness_category,
    overall_notes, technical_note)
  values (
    v_student_id, v_trainer_id, v_review_id, v_attempt, v_date, v_role,
    nullif(p_payload ->> 'duration_minutes', '')::integer,
    v_total, v_quiz_correct, v_quiz_total, coalesce(p_payload -> 'quiz_responses', '[]'::jsonb),
    public.readiness_category_for(v_total),
    nullif(btrim(p_payload ->> 'overall_notes'), ''),
    nullif(btrim(p_payload ->> 'technical_note'), ''))
  returning assessment_id into v_assessment_id;

  insert into public.assessment_evidence (
    assessment_id, criterion_key, score, maximum_score, observation, candidate_evidence)
  select v_assessment_id,
         e ->> 'criterion_key',
         (e ->> 'score')::numeric::integer,
         rc.max_score,
         nullif(btrim(e ->> 'observation'), ''),
         nullif(btrim(e ->> 'candidate_evidence'), '')
  from jsonb_array_elements(p_payload -> 'scores') e
  join public.rubric_criteria rc on rc.criterion_key = e ->> 'criterion_key';

  if jsonb_typeof(p_payload -> 'answers') = 'array' then
    insert into public.assessment_answers (
      assessment_id, question_id, question_category, question_text, display_order,
      candidate_response_notes, positive_observations, improvement_observations,
      follow_up_questions, trainer_comments, star_elements)
    select v_assessment_id,
           q.question_id,
           a ->> 'question_category',
           btrim(a ->> 'question_text'),
           coalesce((a ->> 'display_order')::integer, 0),
           nullif(btrim(a ->> 'candidate_response_notes'), ''),
           nullif(btrim(a ->> 'positive_observations'), ''),
           nullif(btrim(a ->> 'improvement_observations'), ''),
           nullif(btrim(a ->> 'follow_up_questions'), ''),
           nullif(btrim(a ->> 'trainer_comments'), ''),
           coalesce(
             (select array_agg(x) from jsonb_array_elements_text(a -> 'star_elements') x),
             '{}'::text[])
    from jsonb_array_elements(p_payload -> 'answers') a
    left join public.interview_questions q
      on q.question_id = nullif(a ->> 'question_id', '')::uuid;
  end if;

  delete from public.assessment_drafts d
  where d.trainer_id = v_trainer_id and d.student_id = v_student_id;

  return v_assessment_id;
end;
$$;

comment on function public.create_assessment(jsonb) is
  'Creates an immutable assessment with server-side validated scores and calculated total.';
