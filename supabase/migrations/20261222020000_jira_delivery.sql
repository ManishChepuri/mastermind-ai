-- Destinations are trusted operator configuration, never user text or Jira discovery.
create table mastermind_private.jira_destinations (
  id uuid primary key default gen_random_uuid(),
  organization_id uuid not null,
  team_id uuid not null,
  kind text not null check (kind in ('question', 'infrastructure')),
  mode text not null,
  origin text not null,
  project_key text not null check (project_key ~ '^[A-Z][A-Z0-9]{1,19}$'),
  issue_type_id text not null check (issue_type_id ~ '^[1-9][0-9]{0,19}$'),
  active boolean not null default true,
  check ((mode = 'sandbox' and origin ~ '^https://[a-z0-9]([a-z0-9-]*[a-z0-9])?\.atlassian\.net$')
    or (mode = 'synthetic' and origin = 'https://jira.example.invalid')),
  foreign key (organization_id, team_id) references public.teams(organization_id, id) on delete cascade
);
create unique index jira_destinations_active on mastermind_private.jira_destinations(team_id, kind) where active;

create table mastermind_private.jira_deliveries (
  request_id uuid primary key references public.team_requests(id) on delete cascade,
  destination_id uuid not null references mastermind_private.jira_destinations(id) deferrable initially deferred,
  mode text not null,
  origin text not null,
  project_key text not null,
  issue_type_id text not null,
  state text not null default 'queued' check (state in ('queued', 'creating', 'reconciling', 'delivered', 'failed', 'needs_attention')),
  attempts integer not null default 0 check (attempts >= 0),
  next_at timestamptz not null default clock_timestamp(),
  lease uuid,
  lease_until timestamptz,
  issue_id text check (issue_id ~ '^[1-9][0-9]{0,19}$'),
  issue_key text check (issue_key ~ '^[A-Z][A-Z0-9]{1,19}-[1-9][0-9]{0,19}$'),
  issue_url text generated always as (origin || '/browse/' || issue_key) stored,
  issue_status text check (issue_status in ('open', 'in_progress', 'done', 'unknown')),
  checked_at timestamptz,
  observed_at timestamptz,
  problem text check (problem in ('destination_changed', 'mapping_unverified', 'provider_rejected', 'rate_limited',
    'provider_unavailable', 'create_uncertain', 'issue_not_found', 'multiple_matches')),
  check ((lease is null) = (lease_until is null)),
  check ((issue_id is null) = (issue_key is null)),
  check (issue_key is null or split_part(issue_key, '-', 1) = project_key),
  unique (origin, issue_id)
);
create index jira_deliveries_due on mastermind_private.jira_deliveries(mode, origin, next_at)
  where state in ('queued', 'creating', 'reconciling', 'delivered');

create table mastermind_private.request_activity (
  id bigint generated always as identity primary key,
  request_id uuid not null references public.team_requests(id) on delete cascade,
  kind text not null,
  occurred_at timestamptz not null default clock_timestamp(),
  actor_id uuid references auth.users(id) on delete set null
);
create index request_activity_request on mastermind_private.request_activity(request_id, id desc);

alter table mastermind_private.jira_destinations enable row level security;
alter table mastermind_private.jira_deliveries enable row level security;
alter table mastermind_private.request_activity enable row level security;
revoke all on mastermind_private.jira_destinations, mastermind_private.jira_deliveries, mastermind_private.request_activity
  from public, anon, authenticated, service_role;

create function mastermind_private.record_request_activity()
returns trigger language plpgsql set search_path = '' as $$
begin
  if tg_table_name = 'team_requests' then
    if tg_op = 'INSERT' then
      insert into mastermind_private.request_activity(request_id, kind, actor_id)
        values (new.id, case when new.kind = 'infrastructure' then 'infrastructure_submitted' else 'question_handed_off' end, new.requester_id);
      insert into mastermind_private.jira_deliveries(request_id, destination_id, mode, origin, project_key, issue_type_id)
        select new.id, d.id, d.mode, d.origin, d.project_key, d.issue_type_id
        from public.project_request_routes rt join mastermind_private.jira_destinations d
          on d.organization_id = rt.organization_id and d.team_id = rt.receiving_team_id
        where rt.id = new.route_id and d.kind = new.kind and d.active;
    elsif old.reviewed_at is null and new.reviewed_at is not null then
      insert into mastermind_private.request_activity(request_id, kind, actor_id) values (new.id, 'review_started', new.reviewer_id);
    end if;
  elsif tg_table_name = 'team_request_replies' then
    insert into mastermind_private.request_activity(request_id, kind, actor_id)
      values (new.request_id, case when new.version = 1 then 'reply_sent' else 'reply_revised' end, new.author_id);
  elsif tg_table_name = 'team_reply_approvals' then
    if tg_op = 'INSERT' then
      insert into mastermind_private.request_activity(request_id, kind, actor_id) values (new.request_id, 'reply_approved', new.approver_id);
    elsif old.withdrawn_at is null and new.withdrawn_at is not null then
      insert into mastermind_private.request_activity(request_id, kind, actor_id) values (new.request_id, 'approval_withdrawn', new.withdrawn_by);
    end if;
  elsif tg_table_name = 'jira_deliveries' then
    if tg_op = 'INSERT' then
      insert into mastermind_private.request_activity(request_id, kind) values (new.request_id, 'jira_queued');
    elsif old.state in ('failed', 'needs_attention') and new.state in ('queued', 'reconciling', 'delivered') then
      insert into mastermind_private.request_activity(request_id, kind, actor_id) values (new.request_id, 'jira_retry_requested', auth.uid());
    elsif new.state = 'delivered' and old.checked_at is distinct from new.checked_at
        and (old.state <> 'delivered' or old.issue_status is distinct from new.issue_status) then
      insert into mastermind_private.request_activity(request_id, kind)
        values (new.request_id, case when old.issue_id is null then 'jira_delivered' else 'jira_status_updated' end);
    elsif new.state in ('failed', 'reconciling', 'needs_attention') and old.state <> new.state then
      insert into mastermind_private.request_activity(request_id, kind) values (new.request_id, 'jira_' || new.state);
    end if;
  end if;
  return new;
end;
$$;
create trigger request_activity after insert or update of reviewed_at on public.team_requests
  for each row execute function mastermind_private.record_request_activity();
create trigger reply_activity after insert on public.team_request_replies
  for each row execute function mastermind_private.record_request_activity();
create trigger approval_activity after insert or update of withdrawn_at on public.team_reply_approvals
  for each row execute function mastermind_private.record_request_activity();
create trigger jira_delivery_activity after insert or update on mastermind_private.jira_deliveries
  for each row execute function mastermind_private.record_request_activity();

create function mastermind_private.jira_destination_current(j mastermind_private.jira_deliveries, for_create boolean)
returns boolean language sql stable set search_path = '' as $$
  select exists (
    select 1 from mastermind_private.jira_destinations d
    join public.team_requests req on req.id = j.request_id
    join public.project_request_routes rt on rt.id = req.route_id
    where d.id = j.destination_id and d.active and rt.active
      and (d.organization_id, d.team_id, d.kind, d.mode, d.origin, d.project_key, d.issue_type_id) =
          (rt.organization_id, rt.receiving_team_id, req.kind, j.mode, j.origin, j.project_key, j.issue_type_id)
      and (not for_create or (
        mastermind_private.can_open_shared_project(rt.project_id, req.requester_id)
        and mastermind_private.team_permission(rt.sending_team_id, req.requester_id)
        and (req.kind <> 'infrastructure' or exists (
          select 1 from mastermind_private.infrastructure_routes ir where ir.route_id = rt.id
        ))
      ))
  );
$$;

-- A claimed create is still safe to retry until begin_jira_create durably flips its state.
-- A worker that disappears after that transition can only reconcile, never create again.
create function public.claim_jira_delivery(p_mode text, p_origin text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  j mastermind_private.jira_deliveries%rowtype;
begin
  select * into j from mastermind_private.jira_deliveries
    where mode = p_mode and origin = p_origin and state in ('queued', 'creating', 'reconciling', 'delivered')
      and next_at <= clock_timestamp() and (lease is null or lease_until <= clock_timestamp())
    order by next_at, request_id limit 1 for update skip locked;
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

create function public.begin_jira_create(p_request uuid, p_lease uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
  j mastermind_private.jira_deliveries%rowtype;
begin
  select * into j from mastermind_private.jira_deliveries where request_id = p_request and lease = p_lease
    and lease_until > clock_timestamp() + interval '15 seconds' and state = 'queued' for update;
  if not found then return false; end if;
  if not mastermind_private.jira_destination_current(j, true) then
    update mastermind_private.jira_deliveries set state = 'failed', problem = 'destination_changed',
      observed_at = clock_timestamp(), lease = null, lease_until = null
      where request_id = p_request;
    return false;
  end if;
  update mastermind_private.jira_deliveries set state = 'creating' where request_id = p_request;
  return true;
end;
$$;

create function public.finish_jira_delivery(
  p_request uuid, p_lease uuid, p_result text, p_issue_id text, p_issue_key text, p_issue_status text, p_retry_after integer
) returns boolean language plpgsql security definer set search_path = '' as $$
declare
  j mastermind_private.jira_deliveries%rowtype;
  status text;
  delay_seconds integer;
  conflicting_issue boolean := false;
begin
  select * into j from mastermind_private.jira_deliveries where request_id = p_request and lease = p_lease
    and lease_until > clock_timestamp() for update;
  if not found then return false; end if;
  if p_result = 'success' and j.state in ('creating', 'reconciling', 'delivered')
      and p_issue_id is not null and p_issue_key is not null and p_issue_status is not null
      and (j.issue_id is null or j.issue_id = p_issue_id) then
    begin
      update mastermind_private.jira_deliveries set state = 'delivered', issue_id = p_issue_id, issue_key = p_issue_key,
        issue_status = p_issue_status, checked_at = clock_timestamp(), observed_at = clock_timestamp(), problem = null, attempts = 0,
        lease = null, lease_until = null, next_at = clock_timestamp() + interval '15 minutes' where request_id = p_request;
      return true;
    exception when unique_violation then
      conflicting_issue := true;
    end;
  end if;

  if conflicting_issue then
    status := 'needs_attention';
    p_result := 'multiple_matches';
  elsif j.state = 'creating' and p_result = 'create_uncertain' then
    status := 'reconciling';
  elsif j.state in ('queued', 'creating') and p_result in ('provider_rejected', 'mapping_unverified') then
    status := 'failed';
  elsif j.state in ('queued', 'creating') and p_result in ('rate_limited', 'provider_unavailable') then
    status := case when j.attempts < 4 then 'queued' else 'failed' end;
  elsif j.state in ('reconciling', 'delivered') and p_result in
      ('rate_limited', 'provider_unavailable', 'issue_not_found', 'multiple_matches', 'provider_rejected') then
    status := case when p_result in ('multiple_matches', 'provider_rejected') or j.attempts >= 4
      then 'needs_attention' else j.state end;
  else
    return false;
  end if;
  delay_seconds := greatest(least(coalesce(p_retry_after, 0), 86400), (15 * (1 << least(j.attempts, 6))));
  update mastermind_private.jira_deliveries set state = status, problem = p_result, attempts = attempts + 1,
    observed_at = clock_timestamp(), lease = null, lease_until = null, next_at = clock_timestamp() + make_interval(secs => delay_seconds)
    where request_id = p_request;
  return true;
end;
$$;

create function public.retry_jira_delivery(p_request uuid)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  req public.team_requests%rowtype;
  rt public.project_request_routes%rowtype;
  j mastermind_private.jira_deliveries%rowtype;
begin
  select * into req from public.team_requests where id = p_request;
  select * into rt from public.project_request_routes where id = req.route_id;
  if not found or not mastermind_private.can_read_team_request(rt, actor) then
    return jsonb_build_object('state', 'not_found');
  end if;
  if not (req.requester_id = actor and mastermind_private.team_permission(rt.sending_team_id, actor)
      and mastermind_private.can_open_shared_project(rt.project_id, actor))
      and not mastermind_private.team_permission(rt.receiving_team_id, actor) then
    return jsonb_build_object('state', 'forbidden');
  end if;
  select * into j from mastermind_private.jira_deliveries where request_id = p_request for update;
  if not found then return jsonb_build_object('state', 'jira_not_mapped'); end if;
  if j.state in ('failed', 'needs_attention') and not mastermind_private.jira_destination_current(j, j.state = 'failed') then
    return jsonb_build_object('state', 'jira_destination_changed');
  end if;
  if j.state in ('failed', 'needs_attention') then
    update mastermind_private.jira_deliveries set state = case when j.state = 'failed' then 'queued'
        when j.issue_id is not null then 'delivered' else 'reconciling' end,
      attempts = 0, next_at = case when j.problem = 'rate_limited' then greatest(clock_timestamp(), j.next_at)
        else clock_timestamp() end, lease = null, lease_until = null where request_id = p_request;
  end if;
  return jsonb_build_object('state', 'ok', 'request', public.get_team_request(p_request));
end;
$$;

create or replace function mastermind_private.team_request_summary(
  req public.team_requests, route public.project_request_routes, p_user uuid, latest integer
) returns jsonb language sql stable set search_path = '' as $$
  select jsonb_build_object(
    'id', req.id, 'question', req.question, 'shared_context', req.shared_context,
    'kind', req.kind, 'infrastructure', req.infrastructure,
    'sending_team', sender.name, 'receiving_team', receiver.name, 'created_at', req.created_at,
    'reviewed_at', req.reviewed_at, 'status', case when latest is not null then 'answered'
      when req.reviewed_at is not null then 'in_review' else 'open' end,
    'incoming', mastermind_private.team_permission(route.receiving_team_id, p_user),
    'outgoing', mastermind_private.team_permission(route.sending_team_id, p_user)
      and mastermind_private.can_open_shared_project(route.project_id, p_user),
    'jira_status', case when j.state = 'creating' then 'queued' else coalesce(j.state, 'not_connected') end,
    'jira_mode', j.mode, 'jira_key', j.issue_key, 'jira_url', case when j.mode = 'sandbox' then j.issue_url end,
    'jira_issue_status', j.issue_status, 'jira_checked_at', j.checked_at, 'jira_problem', j.problem,
    'can_retry_jira', coalesce(j.state in ('failed', 'needs_attention')
      and mastermind_private.jira_destination_current(j, j.state = 'failed') and (
      mastermind_private.team_permission(route.receiving_team_id, p_user) or (req.requester_id = p_user
        and mastermind_private.team_permission(route.sending_team_id, p_user)
        and mastermind_private.can_open_shared_project(route.project_id, p_user))), false)
  ) from public.teams sender cross join public.teams receiver
    left join mastermind_private.jira_deliveries j on j.request_id = req.id
    where sender.id = route.sending_team_id and receiver.id = route.receiving_team_id;
$$;

create function public.project_request_activity(p_project uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
  with visible_routes as materialized (
    select rt.* from public.project_request_routes rt where rt.project_id = p_project
      and mastermind_private.can_open_shared_project(p_project, auth.uid())
      and mastermind_private.can_read_team_request(rt, auth.uid())
  ), visible_requests as materialized (
    select req.id from public.team_requests req join visible_routes rt on rt.id = req.route_id
  ), activity as (
    select a.*, j.mode from mastermind_private.request_activity a join visible_requests req on req.id = a.request_id
    left join mastermind_private.jira_deliveries j on j.request_id = a.request_id and left(a.kind, 5) = 'jira_'
    order by a.id desc limit 25
  ), connections as (
    select distinct on (d.id) d.id, d.mode, d.kind, team.name, j.state, j.problem, j.checked_at
    from mastermind_private.jira_destinations d join visible_routes rt on rt.receiving_team_id = d.team_id and rt.active
    join public.teams team on team.id = d.team_id
    left join (mastermind_private.jira_deliveries j join visible_requests req on req.id = j.request_id)
      on j.destination_id = d.id and (j.mode, j.origin, j.project_key, j.issue_type_id) = (d.mode, d.origin, d.project_key, d.issue_type_id)
    where d.active and (d.kind = 'question' or exists (
      select 1 from mastermind_private.infrastructure_routes ir where ir.route_id = rt.id
    ))
    order by d.id, j.observed_at desc nulls last, j.next_at desc nulls last, j.request_id
  )
  select jsonb_build_object(
    'activity', coalesce((select jsonb_agg(jsonb_build_object('id', a.id::text, 'request_id', a.request_id,
      'kind', a.kind, 'occurred_at', a.occurred_at, 'jira_mode', a.mode) order by a.id desc) from activity a), '[]'::jsonb),
    'connections', coalesce((select jsonb_agg(jsonb_build_object('id', c.id, 'mode', c.mode, 'kind', c.kind,
      'team', c.name, 'checked_at', c.checked_at, 'status', case when c.problem is not null then 'degraded'
        when c.checked_at is not null then 'verified' else 'unverified' end) order by c.name, c.kind, c.id)
      from connections c), '[]'::jsonb)
  );
$$;

revoke all on function mastermind_private.record_request_activity(),
  mastermind_private.jira_destination_current(mastermind_private.jira_deliveries, boolean),
  public.claim_jira_delivery(text, text), public.begin_jira_create(uuid, uuid),
  public.finish_jira_delivery(uuid, uuid, text, text, text, text, integer),
  public.retry_jira_delivery(uuid), public.project_request_activity(uuid)
  from public, anon, authenticated, service_role;
grant execute on function public.claim_jira_delivery(text, text), public.begin_jira_create(uuid, uuid),
  public.finish_jira_delivery(uuid, uuid, text, text, text, text, integer) to service_role;
grant execute on function public.retry_jira_delivery(uuid), public.project_request_activity(uuid) to authenticated;
