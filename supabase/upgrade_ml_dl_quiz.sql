-- =============================================================================
-- UPGRADE: 15 ML/DL questions inside the HR mock interview + combined final score.
-- Run ONCE in the Supabase SQL editor on a project set up before this feature.
-- Fresh installations do not need it (schema.sql already includes it). Safe to re-run.
--
-- Final score = HR interview score (out of 100) + one mark per correct ML/DL
-- answer (out of 15) = out of 115. The readiness category (A–D) stays based on
-- the HR score out of 100, so existing assessments keep their categories.
-- Existing assessments have no ML/DL answers: their final score = HR score / 100.
-- =============================================================================

alter table public.assessments
  add column if not exists quiz_correct integer,
  add column if not exists quiz_total integer,
  add column if not exists quiz_responses jsonb not null default '[]'::jsonb;

-- (Re)create the generated columns so they always use the formula below.
alter table public.assessments drop column if exists final_score;
alter table public.assessments drop column if exists final_max;
alter table public.assessments
  add column final_score integer generated always as (total_score + coalesce(quiz_correct, 0)) stored,
  add column final_max integer generated always as (100 + coalesce(quiz_total, 0)) stored;

alter table public.assessments drop constraint if exists assessments_quiz_pair;
alter table public.assessments drop constraint if exists assessments_quiz_range;
alter table public.assessments drop constraint if exists assessments_category_matches_final;
alter table public.assessments drop constraint if exists assessments_category_matches_total;
alter table public.assessments
  add constraint assessments_quiz_pair check ((quiz_correct is null) = (quiz_total is null)),
  add constraint assessments_quiz_range check (quiz_total is null or (quiz_total between 1 and 50
                                                                   and quiz_correct between 0 and quiz_total)),
  add constraint assessments_category_matches_total
    check (readiness_category = public.readiness_category_for(total_score));

drop function if exists public.readiness_category_for_score(numeric);

-- The only way to create an assessment (now also stores the ML/DL answers).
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

revoke execute on function public.create_assessment(jsonb) from public, anon;
grant execute on function public.create_assessment(jsonb) to authenticated;
