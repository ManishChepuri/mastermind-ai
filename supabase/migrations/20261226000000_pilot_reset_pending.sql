-- The wake-on-request worker resumes an interrupted reset whenever it wakes, without starting a new one.
create function public.pilot_reset_pending(p_org uuid)
returns boolean language sql stable security definer set search_path = '' as $$
  select c.reset_phase is not null from mastermind_private.public_pilot c where c.organization_id = p_org;
$$;

revoke all on function public.pilot_reset_pending(uuid) from public, anon, authenticated, service_role;
grant execute on function public.pilot_reset_pending(uuid) to service_role;

-- Seconds until the earliest Jira delivery or index retry the pilot worker could next claim, or null when none waits.
create function public.pilot_next_work_seconds(p_org uuid, p_profile text, p_mode text, p_origin text, p_project text)
returns integer language sql stable security definer set search_path = '' as $$
  select ceil(greatest(0, extract(epoch from min(w.due) - clock_timestamp())))::integer from (
    select greatest(d.next_at, coalesce(d.lease_until, d.next_at)) as due from mastermind_private.jira_deliveries d
      where d.mode = p_mode and d.origin = p_origin and d.project_key = p_project
        and d.state in ('queued', 'creating', 'reconciling', 'delivered') and exists (
          select 1 from public.team_requests r join public.project_request_routes rt on rt.id = r.route_id
          join mastermind_private.public_pilot c on c.organization_id = rt.organization_id
          where r.id = d.request_id and c.organization_id = p_org and c.reset_phase is null
        )
    union all
    select coalesce(r.attempted_at + interval '1 hour', now())
      from mastermind_private.current_knowledge k join mastermind_private.public_pilot c using (organization_id)
      left join mastermind_private.knowledge_index_receipts r
        on r.source_id = k.id and r.revision = k.revision and r.profile = p_profile
      where k.organization_id = p_org and c.reset_phase is null and r.ready is distinct from true
  ) w;
$$;

revoke all on function public.pilot_next_work_seconds(uuid, text, text, text, text) from public, anon, authenticated, service_role;
grant execute on function public.pilot_next_work_seconds(uuid, text, text, text, text) to service_role;
