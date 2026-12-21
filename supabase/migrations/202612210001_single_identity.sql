begin;

create function public.require_original_identity()
returns trigger language plpgsql set search_path = '' as $$
begin
  if exists (select 1 from auth.identities where user_id = new.user_id and provider <> new.provider) then
    raise exception 'Use the original sign-in method for this email.';
  end if;
  return new;
end;
$$;

revoke all on function public.require_original_identity() from public, anon, authenticated;

create trigger require_original_identity
before insert on auth.identities
for each row execute function public.require_original_identity();

commit;
