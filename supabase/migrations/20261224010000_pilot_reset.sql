-- Pause mutable pilot operations, then drain existing provider leases before cleanup.
alter table mastermind_private.public_pilot add column reset_lease uuid,
  add column reset_lease_until timestamptz,
  add check ((reset_lease is null) = (reset_lease_until is null));

create function mastermind_private.pause_pilot_handoff_writes()
returns trigger language plpgsql security definer set search_path = '' as $$
declare
  phase text;
  org uuid;
begin
  if auth.uid() is null then return new; end if;
  if tg_table_name = 'team_requests' then
    select rt.organization_id into org from public.project_request_routes rt where rt.id = new.route_id;
  else
    select rt.organization_id into org from public.project_request_routes rt join public.team_requests r on r.route_id = rt.id
      where r.id = new.request_id;
  end if;
  select c.reset_phase into phase from mastermind_private.public_pilot c where c.organization_id = org;
  if not found then return new; end if;
  if phase is null then
    select c.reset_phase into phase from mastermind_private.public_pilot c where c.organization_id = org for share;
  end if;
  if phase is not null then raise sqlstate 'PT503' using message = 'pilot_reset'; end if;
  return new;
end;
$$;
create trigger pilot_pause_requests before insert or update on public.team_requests
  for each row execute function mastermind_private.pause_pilot_handoff_writes();
create trigger pilot_pause_replies before insert or update on public.team_request_replies
  for each row execute function mastermind_private.pause_pilot_handoff_writes();
create trigger pilot_pause_approvals before update on public.team_reply_approvals
  for each row execute function mastermind_private.pause_pilot_handoff_writes();

create or replace function public.knowledge_index_job_is_current(p_source uuid, p_revision text)
returns boolean language sql stable security definer set search_path = '' as $$
  select exists (select 1 from mastermind_private.current_knowledge k where k.id = p_source and k.revision = p_revision
    and not exists (select 1 from mastermind_private.public_pilot c where c.organization_id = k.organization_id
      and c.reset_phase is not null and (c.reset_phase <> 'rebuilding' or c.seed_document_id <> k.id)));
$$;

-- Periodic ticks touch only the enrolled organization and retry failed indexing slowly.
create function public.read_pilot_knowledge_index_jobs(p_org uuid, p_profile text, p_limit integer)
returns jsonb language sql stable security definer set search_path = '' as $$
  select coalesce(jsonb_agg(item), '[]'::jsonb) from (
    select to_jsonb(k) - 'sending_team_id' - 'receiving_team_id' as item
    from mastermind_private.current_knowledge k join mastermind_private.public_pilot c using (organization_id)
    left join mastermind_private.knowledge_index_receipts r
      on r.source_id = k.id and r.revision = k.revision and r.profile = p_profile
    where k.organization_id = p_org and c.reset_phase is null and r.ready is distinct from true
      and (r.attempted_at is null or r.attempted_at < now() - interval '1 hour')
    order by r.attempted_at nulls first, k.published_at, k.id limit greatest(1, least(p_limit, 4))
  ) jobs;
$$;

create function mastermind_private.claim_scoped_jira_delivery(p_mode text, p_origin text, p_org uuid, p_project text)
returns jsonb language plpgsql set search_path = '' as $$
declare
  j mastermind_private.jira_deliveries%rowtype;
begin
  select d.* into j from mastermind_private.jira_deliveries d
    where d.mode = p_mode and d.origin = p_origin and d.state in ('queued', 'creating', 'reconciling', 'delivered')
      and d.next_at <= clock_timestamp() and (d.lease is null or d.lease_until <= clock_timestamp())
      and (p_org is null or (d.project_key = p_project and exists (
        select 1 from public.team_requests r join public.project_request_routes rt on rt.id = r.route_id
        join mastermind_private.public_pilot c on c.organization_id = rt.organization_id
        where r.id = d.request_id and c.organization_id = p_org and c.reset_phase is null
      )))
    order by d.next_at, d.request_id limit 1 for update of d skip locked;
  if not found then return null; end if;
  if not mastermind_private.jira_destination_current(j, j.state = 'queued' and j.issue_id is null) then
    update mastermind_private.jira_deliveries set lease = null, lease_until = null, problem = 'destination_changed',
      observed_at = clock_timestamp(), state = case when j.state = 'queued' and j.issue_id is null then 'failed' else 'needs_attention' end
      where request_id = j.request_id;
    return null;
  end if;
  update mastermind_private.jira_deliveries set lease = gen_random_uuid(), lease_until = clock_timestamp() + interval '60 seconds',
    state = case when j.state = 'creating' then 'reconciling' else j.state end,
    problem = case when j.state = 'creating' then 'create_uncertain' else j.problem end
    where request_id = j.request_id returning * into j;
  return jsonb_build_object('id', j.request_id, 'lease', j.lease, 'mode', j.mode, 'origin', j.origin,
    'project_key', j.project_key, 'issue_type_id', j.issue_type_id, 'issue_id', j.issue_id, 'state', j.state);
end;
$$;

create or replace function public.claim_jira_delivery(p_mode text, p_origin text)
returns jsonb language sql security definer set search_path = '' as $$
  select mastermind_private.claim_scoped_jira_delivery(p_mode, p_origin, null, null);
$$;

create function public.claim_pilot_jira_delivery(p_mode text, p_origin text, p_org uuid, p_project text)
returns jsonb language sql security definer set search_path = '' as $$
  select case when p_org is not null and p_project is not null then
    mastermind_private.claim_scoped_jira_delivery(p_mode, p_origin, p_org, p_project) end;
$$;

-- The scheduled worker holds a bounded lease and can safely resume the last durable step.
-- SQL only deletes visitor-created rows in the operator-configured fictional organization.
create function public.pilot_reset_step(p_org uuid, p_lease uuid, p_step text, p_profile text default null)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  c mastermind_private.public_pilot%rowtype;
  now_at timestamptz := clock_timestamp();
  today date := (now_at at time zone 'UTC')::date;
  wait_seconds integer;
  seed jsonb;
begin
  if p_lease is null then raise exception 'Missing pilot reset lease'; end if;
  select * into strict c from mastermind_private.public_pilot where organization_id = p_org for update;
  if not exists (select 1 from public.project_documents d join public.projects p on p.id = d.project_id
    where d.id = c.seed_document_id and p.organization_id = p_org) then
    raise exception 'Seed document must belong to the enrolled pilot';
  end if;
  if p_step = 'claim' then
    if c.reset_phase is null and c.last_reset_day = today then return jsonb_build_object('phase', 'done'); end if;
    if c.reset_lease is distinct from p_lease and c.reset_lease_until > now_at then
      return jsonb_build_object('phase', 'busy');
    end if;
    if c.reset_lease is distinct from p_lease or c.reset_lease_until <= now_at then
      update mastermind_private.public_pilot set reset_lease = p_lease, reset_lease_until = now_at + interval '5 minutes',
        reset_started_at = coalesce(reset_started_at, now_at), reset_phase = coalesce(reset_phase, 'draining')
        where organization_id = p_org returning * into c;
    end if;
  elsif c.reset_lease is distinct from p_lease or c.reset_lease_until <= now_at then
    raise exception 'Pilot reset lease not held';
  elsif p_step = 'release' then
    update mastermind_private.public_pilot set reset_lease = null, reset_lease_until = null where organization_id = p_org;
    return jsonb_build_object('phase', c.reset_phase);
  elsif p_step = 'clear' and c.reset_phase = 'draining' and c.reset_started_at <= now_at - interval '65 seconds' then
    delete from mastermind_private.knowledge_index_receipts kr where kr.source_id in (
      select d.id from public.project_documents d join public.projects p on p.id = d.project_id where p.organization_id = p_org
      union all
      select a.source_id from public.team_reply_approvals a join public.projects p on p.id = a.audience_project_id
        where p.organization_id = p_org
    );
    delete from mastermind_private.project_questions q using public.projects p
      where p.id = q.project_id and p.organization_id = p_org;
    delete from public.team_requests r using public.project_request_routes rt
      where rt.id = r.route_id and rt.organization_id = p_org;
    delete from public.project_documents d using public.projects p
      where p.id = d.project_id and p.organization_id = p_org and d.id <> c.seed_document_id;
    -- Retain today's charges even after a manual or scheduled reset.
    delete from mastermind_private.pilot_daily_usage where utc_day < today;
    delete from mastermind_private.pilot_sessions where created_at < now_at - interval '2 days';
    delete from mastermind_private.pilot_jira_archive where organization_id = p_org and labeled_at < now_at - interval '7 days';
    update mastermind_private.public_pilot set reset_phase = 'cleared' where organization_id = p_org returning * into c;
  elsif p_step = 'rebuild' and c.reset_phase = 'cleared' then
    update mastermind_private.public_pilot set reset_phase = 'rebuilding' where organization_id = p_org returning * into c;
  elsif p_step = 'finish' and c.reset_phase = 'rebuilding' then
    if not exists (select 1 from mastermind_private.current_knowledge k join mastermind_private.knowledge_index_receipts r
      on r.source_id = k.id and r.revision = k.revision and r.profile = p_profile and r.ready
      where k.id = c.seed_document_id and k.organization_id = p_org) then
      raise exception 'The pilot seed is not indexed';
    end if;
    update mastermind_private.public_pilot set reset_phase = null, reset_started_at = null, reset_lease = null,
      reset_lease_until = null, last_reset_day = today where organization_id = p_org;
    return jsonb_build_object('phase', 'done');
  else
    raise exception 'Unexpected pilot reset transition';
  end if;
  if c.reset_phase = 'draining' then
    wait_seconds := greatest(0, ceil(extract(epoch from (c.reset_started_at + interval '65 seconds' - now_at)))::integer);
  elsif c.reset_phase = 'rebuilding' then
    select to_jsonb(k) - 'sending_team_id' - 'receiving_team_id' into strict seed from mastermind_private.current_knowledge k
      where k.id = c.seed_document_id and k.organization_id = p_org;
  end if;
  return jsonb_build_object('phase', c.reset_phase, 'wait', coalesce(wait_seconds, 0), 'seed', seed);
end;
$$;

create function public.pilot_jira_archive_jobs(p_org uuid, p_lease uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
  select coalesce(jsonb_agg(to_jsonb(j)), '[]'::jsonb) from (
    select a.request_id, a.mode, a.origin, a.project_key, a.issue_type_id, a.issue_id
    from mastermind_private.pilot_jira_archive a join mastermind_private.public_pilot c using (organization_id)
    where a.organization_id = p_org and a.labeled_at is null and c.reset_lease = p_lease and c.reset_lease_until > now()
      and c.reset_phase in ('cleared', 'rebuilding')
    order by a.checked_at nulls first, a.created_at, a.request_id limit 12
  ) j;
$$;

create function public.record_pilot_jira_archive(p_org uuid, p_lease uuid, p_request uuid, p_labeled boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
  update mastermind_private.pilot_jira_archive a set checked_at = clock_timestamp(),
    labeled_at = case when p_labeled then clock_timestamp() else null end
    from mastermind_private.public_pilot c where c.organization_id = a.organization_id and c.organization_id = p_org
      and c.reset_lease = p_lease and c.reset_lease_until > clock_timestamp() and a.request_id = p_request and a.labeled_at is null;
  return found;
end;
$$;

revoke all on function mastermind_private.pause_pilot_handoff_writes(), public.pilot_reset_step(uuid, uuid, text, text),
  public.pilot_jira_archive_jobs(uuid, uuid), public.record_pilot_jira_archive(uuid, uuid, uuid, boolean),
  public.read_pilot_knowledge_index_jobs(uuid, text, integer), public.claim_pilot_jira_delivery(text, text, uuid, text),
  mastermind_private.claim_scoped_jira_delivery(text, text, uuid, text) from public, anon, authenticated, service_role;
grant execute on function public.pilot_reset_step(uuid, uuid, text, text), public.pilot_jira_archive_jobs(uuid, uuid),
  public.record_pilot_jira_archive(uuid, uuid, uuid, boolean), public.read_pilot_knowledge_index_jobs(uuid, text, integer),
  public.claim_pilot_jira_delivery(text, text, uuid, text) to service_role;
