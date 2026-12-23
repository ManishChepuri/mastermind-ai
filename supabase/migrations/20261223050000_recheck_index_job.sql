-- A lease-free, idempotent worker can retry a batch, but a candidate may have
-- been superseded or withdrawn while earlier candidates were processing.
create function public.knowledge_index_job_is_current(p_source uuid, p_revision text)
returns boolean language sql stable security definer set search_path = '' as $$
  select exists (select 1 from mastermind_private.current_knowledge where id = p_source and revision = p_revision);
$$;
revoke all on function public.knowledge_index_job_is_current(uuid, text) from public, anon, authenticated, service_role;
grant execute on function public.knowledge_index_job_is_current(uuid, text) to service_role;
