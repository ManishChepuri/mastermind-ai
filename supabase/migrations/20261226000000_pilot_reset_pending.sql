-- The wake-on-request worker resumes an interrupted reset whenever it wakes, without starting a new one.
create function public.pilot_reset_pending(p_org uuid)
returns boolean language sql stable security definer set search_path = '' as $$
  select c.reset_phase is not null from mastermind_private.public_pilot c where c.organization_id = p_org;
$$;

revoke all on function public.pilot_reset_pending(uuid) from public, anon, authenticated, service_role;
grant execute on function public.pilot_reset_pending(uuid) to service_role;
