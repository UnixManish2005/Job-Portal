-- =============================================================================
-- Private resume storage. Run after policies.sql.
-- Files are stored at '<student_id>/<random-uuid>.<pdf|docx>'.
-- The bucket is PRIVATE (no public URLs); only active trainers can read,
-- upload or delete objects in it. Size and MIME type are also enforced by
-- the bucket itself, in addition to validation in the app.
-- =============================================================================

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'resumes', 'resumes', false, 5242880,
  array['application/pdf',
        'application/vnd.openxmlformats-officedocument.wordprocessingml.document']
)
on conflict (id) do update
  set public = false,
      file_size_limit = excluded.file_size_limit,
      allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists resumes_bucket_select on storage.objects;
create policy resumes_bucket_select on storage.objects
  for select to authenticated
  using (bucket_id = 'resumes' and public.is_trainer());

drop policy if exists resumes_bucket_insert on storage.objects;
create policy resumes_bucket_insert on storage.objects
  for insert to authenticated
  with check (bucket_id = 'resumes' and public.is_trainer());

drop policy if exists resumes_bucket_delete on storage.objects;
create policy resumes_bucket_delete on storage.objects
  for delete to authenticated
  using (bucket_id = 'resumes' and public.is_trainer());
