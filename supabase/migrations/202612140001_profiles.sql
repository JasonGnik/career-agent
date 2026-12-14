begin;

create table public.profile_snapshots (
  user_id uuid primary key references auth.users(id) on delete cascade,
  sha256 text not null check (sha256 ~ '^[0-9a-f]{64}$'),
  counts jsonb not null check (jsonb_typeof(counts) = 'object'),
  saved_at timestamptz not null default now()
);
alter table public.profile_snapshots enable row level security;
revoke all on public.profile_snapshots from public, anon, authenticated;
grant select, insert, update on public.profile_snapshots to authenticated;
create policy own_snapshot on public.profile_snapshots for all to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

insert into storage.buckets(id, name, public, file_size_limit)
values ('career-profiles', 'career-profiles', false, 50000000);

create policy read_own_profile on storage.objects for select to authenticated
  using (bucket_id = 'career-profiles' and split_part(name, '/', 1) = (select auth.uid())::text);
create policy write_own_profile on storage.objects for insert to authenticated
  with check (bucket_id = 'career-profiles' and split_part(name, '/', 1) = (select auth.uid())::text
              and name ~ '^[0-9a-f-]{36}/[0-9a-f]{64}\.careerprofile$');
create policy remove_own_profile on storage.objects for delete to authenticated
  using (bucket_id = 'career-profiles' and split_part(name, '/', 1) = (select auth.uid())::text);

create policy replace_own_profile on storage.objects for update to authenticated
  using (bucket_id = 'career-profiles' and split_part(name, '/', 1) = (select auth.uid())::text)
  with check (bucket_id = 'career-profiles' and split_part(name, '/', 1) = (select auth.uid())::text
              and name ~ '^[0-9a-f-]{36}/[0-9a-f]{64}\.careerprofile$');

commit;
