begin;

create role career_account_closure nologin noinherit;
grant usage on schema auth, storage to career_account_closure;
grant execute on function auth.uid(), auth.jwt() to career_account_closure;
grant select(id, email), update(id), delete on auth.users to career_account_closure;
grant select(id, user_id, created_at), update(id) on auth.sessions to career_account_closure;
grant select(bucket_id, name) on storage.objects to career_account_closure;
create policy closure_check on storage.objects for select to career_account_closure
  using (bucket_id = 'career-profiles' and split_part(name, '/', 1) = (select auth.uid())::text);

create function public.delete_my_account(confirm_email text)
returns text language plpgsql security definer set search_path = '' as $$
declare
  caller uuid := auth.uid();
begin
  perform 1 from auth.users where id = caller and email is not null and btrim(confirm_email) <> ''
    and lower(email) = lower(btrim(confirm_email)) for update;
  if not found then
    return 'denied';
  end if;

  perform 1 from auth.sessions
    where id = (auth.jwt() ->> 'session_id')::uuid and user_id = caller
      and created_at > now() - interval '10 minutes'
    for update;
  if not found then
    return 'reauthenticate';
  end if;

  if exists (select 1 from storage.objects where bucket_id = 'career-profiles'
             and split_part(name, '/', 1) = caller::text) then
    return 'delete_backup';
  end if;
  delete from auth.users where id = caller;
  if not found then
    return 'denied';
  end if;
  return 'deleted';
end;
$$;
revoke all on function public.delete_my_account(text) from public, anon;
grant execute on function public.delete_my_account(text) to authenticated;

-- An unexpired JWT must not be able to write new backups after account deletion.
create function public.has_profile_owner()
returns boolean language plpgsql security definer set search_path = '' as $$
begin
  perform 1 from auth.users where id = auth.uid() for key share;
  return found;
end;
$$;
revoke all on function public.has_profile_owner() from public, anon;
grant execute on function public.has_profile_owner() to authenticated;

create policy require_profile_owner on storage.objects as restrictive for insert to authenticated
  with check (bucket_id <> 'career-profiles' or (select public.has_profile_owner()));

grant create on schema public to career_account_closure;
alter function public.delete_my_account(text) owner to career_account_closure;
alter function public.has_profile_owner() owner to career_account_closure;
revoke create on schema public from career_account_closure;

commit;
