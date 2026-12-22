-- Admin-provisioned teams and explicit, project-scoped routes. A route never grants project access.
create table public.teams (
  id uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  name text not null check (char_length(btrim(name)) between 1 and 120),
  unique (organization_id, id)
);

create table public.team_members (
  organization_id uuid not null,
  team_id uuid not null,
  user_id uuid not null,
  active boolean not null default true,
  can_approve boolean not null default false,
  primary key (team_id, user_id),
  foreign key (organization_id, team_id) references public.teams(organization_id, id) on delete cascade,
  foreign key (organization_id, user_id) references public.organization_members(organization_id, user_id) on delete cascade
);
create index team_members_user_idx on public.team_members(user_id, team_id);

create table public.project_request_routes (
  id uuid primary key default gen_random_uuid(),
  organization_id uuid not null,
  project_id uuid not null,
  sending_team_id uuid not null,
  receiving_team_id uuid not null,
  -- This is explicitly permitted handoff context, not the project's general metadata.
  shared_context text not null check (char_length(btrim(shared_context)) between 1 and 240),
  active boolean not null default true,
  check (sending_team_id <> receiving_team_id),
  unique (project_id, sending_team_id, receiving_team_id),
  foreign key (organization_id, project_id) references public.projects(organization_id, id) on delete cascade,
  foreign key (organization_id, sending_team_id) references public.teams(organization_id, id) on delete cascade,
  foreign key (organization_id, receiving_team_id) references public.teams(organization_id, id) on delete cascade
);

create table public.team_requests (
  id uuid primary key default gen_random_uuid(),
  route_id uuid not null references public.project_request_routes(id) on delete cascade,
  requester_id uuid not null references auth.users(id) on delete cascade,
  question text not null check (char_length(question) between 1 and 2000 and question ~ '[^[:space:]]'),
  shared_context text not null,
  created_at timestamptz not null default clock_timestamp(),
  reviewed_at timestamptz,
  reviewer_id uuid references auth.users(id) on delete set null
);
create index team_requests_route_idx on public.team_requests(route_id, created_at desc, id desc);
create index team_requests_dedup_idx on public.team_requests(route_id, requester_id);

create table public.team_request_replies (
  request_id uuid not null references public.team_requests(id) on delete cascade,
  version integer not null check (version > 0),
  body text not null check (char_length(body) between 1 and 6000 and body ~ '[^[:space:]]'),
  author_id uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default clock_timestamp(),
  primary key (request_id, version)
);

create table public.team_reply_approvals (
  request_id uuid not null,
  version integer not null,
  approver_id uuid references auth.users(id) on delete set null,
  audience_project_id uuid not null references public.projects(id) on delete cascade,
  audience_sending_team_id uuid not null references public.teams(id) on delete cascade,
  audience_receiving_team_id uuid not null references public.teams(id) on delete cascade,
  approved_at timestamptz not null default clock_timestamp(),
  withdrawn_at timestamptz,
  withdrawn_by uuid references auth.users(id) on delete set null,
  primary key (request_id, version),
  foreign key (request_id, version) references public.team_request_replies(request_id, version) on delete cascade
);

create table mastermind_private.question_request_links (
  question_id uuid primary key references mastermind_private.project_questions(id) on delete cascade,
  request_id uuid not null references public.team_requests(id) on delete cascade
);

alter table public.teams enable row level security;
alter table public.team_members enable row level security;
alter table public.project_request_routes enable row level security;
alter table public.team_requests enable row level security;
alter table public.team_request_replies enable row level security;
alter table public.team_reply_approvals enable row level security;
alter table mastermind_private.question_request_links enable row level security;

-- No direct client reads or writes, even for participants. The narrow RPCs below
-- control the projection and re-evaluate current membership for each operation.
revoke all on public.teams, public.team_members, public.project_request_routes, public.team_requests,
  public.team_request_replies, public.team_reply_approvals, mastermind_private.question_request_links
  from public, anon, authenticated, service_role;
grant all on public.teams, public.team_members to service_role;
grant select, insert on public.project_request_routes to service_role;
-- Deactivate a route instead of changing the audience of already shared requests.
grant update (active, shared_context) on public.project_request_routes to service_role;
grant select on public.team_requests, public.team_request_replies, public.team_reply_approvals to service_role;

-- Keep in step with the shared-project portion of visible_projects. These helpers
-- run within the RPC owner context, so relying on the projects table's RLS here would bypass it.
create function mastermind_private.can_open_shared_project(p_project uuid, p_user uuid)
returns boolean language sql stable set search_path = '' as $$
  select exists (
    select 1 from public.projects p
    join public.organization_members om on om.organization_id = p.organization_id and om.user_id = p_user and om.active
    where p.id = p_project and p.visibility = 'shared' and (
      p.creator_id = p_user or exists (select 1 from public.project_members pm where pm.project_id = p.id and pm.user_id = p_user)
    )
  );
$$;

create function mastermind_private.team_permission(p_team uuid, p_user uuid, p_approve boolean default false)
returns boolean language sql stable set search_path = '' as $$
  select exists (
    select 1 from public.team_members tm
    join public.organization_members om using (organization_id, user_id)
    where tm.team_id = p_team and tm.user_id = p_user and tm.active and om.active and (not p_approve or tm.can_approve)
  );
$$;

create function mastermind_private.can_read_team_request(route public.project_request_routes, p_user uuid)
returns boolean language sql stable set search_path = '' as $$
  select mastermind_private.team_permission(route.receiving_team_id, p_user) or (
    mastermind_private.team_permission(route.sending_team_id, p_user)
    and mastermind_private.can_open_shared_project(route.project_id, p_user)
  );
$$;

create function public.team_request_options(p_project uuid)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare actor uuid := auth.uid();
begin
  -- A private or invisible project has no shareable routes or linked handoffs.
  if not mastermind_private.can_open_shared_project(p_project, actor) then
    return jsonb_build_object('routes', '[]'::jsonb, 'links', '[]'::jsonb);
  end if;
  return jsonb_build_object(
    'routes', coalesce((select jsonb_agg(jsonb_build_object(
        'id', route.id, 'sending_team', sender.name, 'receiving_team', receiver.name, 'shared_context', route.shared_context
      ) order by receiver.name, sender.name, route.id)
      from public.project_request_routes route join public.teams sender on sender.id = route.sending_team_id
      join public.teams receiver on receiver.id = route.receiving_team_id
      where route.project_id = p_project and route.active and mastermind_private.team_permission(route.sending_team_id, actor)), '[]'::jsonb),
    'links', coalesce((select jsonb_agg(jsonb_build_object('question_id', q.id, 'request_id', link.request_id))
      from (select id from mastermind_private.project_questions where project_id = p_project and author_id = actor and outcome is not null
            order by created_at desc, id desc limit 50) q
      join mastermind_private.question_request_links link on link.question_id = q.id
      join public.team_requests req on req.id = link.request_id
      join public.project_request_routes route on route.id = req.route_id
      where mastermind_private.can_read_team_request(route, actor)), '[]'::jsonb));
end;
$$;

create function mastermind_private.team_request_summary(
  req public.team_requests, route public.project_request_routes, p_user uuid, latest integer
) returns jsonb language sql stable set search_path = '' as $$
  select jsonb_build_object(
    'id', req.id, 'question', req.question, 'shared_context', req.shared_context,
    'sending_team', sender.name, 'receiving_team', receiver.name, 'created_at', req.created_at,
    'reviewed_at', req.reviewed_at, 'status', case when latest is not null then 'answered'
      when req.reviewed_at is not null then 'in_review' else 'open' end,
    'incoming', mastermind_private.team_permission(route.receiving_team_id, p_user),
    'outgoing', mastermind_private.team_permission(route.sending_team_id, p_user)
      and mastermind_private.can_open_shared_project(route.project_id, p_user),
    'jira_status', 'not_connected'
  ) from public.teams sender, public.teams receiver
    where sender.id = route.sending_team_id and receiver.id = route.receiving_team_id;
$$;

create function public.list_team_requests(p_project uuid, p_filter text, p_before uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
  with cursor_row as (
    select req.created_at, req.id from public.team_requests req
    join public.project_request_routes route on route.id = req.route_id
    where req.id = p_before and mastermind_private.can_read_team_request(route, auth.uid())
  ), page as (
    select req.created_at, req.id, mastermind_private.team_request_summary(req, route, auth.uid(), reply.version) as item
    from public.team_requests req
    join public.project_request_routes route on route.id = req.route_id
    left join lateral (select version from public.team_request_replies where request_id = req.id order by version desc limit 1) reply on true
    where mastermind_private.can_read_team_request(route, auth.uid())
      and (p_project is null or (route.project_id = p_project and mastermind_private.can_open_shared_project(p_project, auth.uid())))
      and (p_before is null or (req.created_at, req.id) < (select created_at, id from cursor_row))
      and case p_filter
        when 'all' then p_project is not null
        when 'incoming' then reply.version is null and mastermind_private.team_permission(route.receiving_team_id, auth.uid())
        when 'waiting' then reply.version is null and mastermind_private.team_permission(route.sending_team_id, auth.uid())
          and mastermind_private.can_open_shared_project(route.project_id, auth.uid())
        when 'answered' then reply.version is not null
        else false end
    order by req.created_at desc, req.id desc limit 51
  )
  select jsonb_build_object('requests', coalesce((select jsonb_agg(item order by created_at desc, id desc)
      from (select * from page order by created_at desc, id desc limit 50) first_page), '[]'::jsonb),
    'next_before', case when (select count(*) from page) > 50 then (
      select id from page order by created_at desc, id desc offset 49 limit 1) end);
$$;

create function public.get_team_request(p_request uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
  select mastermind_private.team_request_summary(req, route, auth.uid(), latest.version) || jsonb_build_object(
    'can_approve', mastermind_private.team_permission(route.receiving_team_id, auth.uid(), true),
    'replies', coalesce((select jsonb_agg(jsonb_build_object(
      'version', reply.version, 'body', reply.body, 'created_at', reply.created_at,
      'approval_status', case when approval.withdrawn_at is not null then 'withdrawn'
        when reply.version < latest.version then 'superseded' when approval.version is not null then 'approved' else 'unapproved' end,
      'approval', case when approval.version is not null then jsonb_build_object(
        'approved_at', approval.approved_at, 'withdrawn_at', approval.withdrawn_at,
        'sending_team_id', approval.audience_sending_team_id, 'sending_team', sender.name,
        'receiving_team_id', approval.audience_receiving_team_id, 'receiving_team', receiver.name,
        'scope', 'original_project'
      ) end
    ) order by reply.version desc)
    from public.team_request_replies reply
    left join public.team_reply_approvals approval using (request_id, version)
    left join public.teams sender on sender.id = approval.audience_sending_team_id
    left join public.teams receiver on receiver.id = approval.audience_receiving_team_id
    where reply.request_id = req.id), '[]'::jsonb)
  ) from public.team_requests req
  join public.project_request_routes route on route.id = req.route_id
  left join lateral (select version from public.team_request_replies where request_id = req.id order by version desc limit 1) latest on true
  where req.id = p_request and mastermind_private.can_read_team_request(route, auth.uid());
$$;

-- Catch common labeled secrets, payment-card-like numbers and US SSNs. This is
-- defense in depth, not a claim that arbitrary text is safe to share.
create function mastermind_private.has_sensitive_handoff_text(p_text text)
returns boolean language sql immutable set search_path = '' as $$
  select p_text ~* '\m(password|api[_ -]?key|token|secret)[[:space:]]*[:=][[:space:]]*[^[:space:],;]+'
    or p_text ~ '\m[0-9]{3}-[0-9]{2}-[0-9]{4}\M'
    or p_text ~ '\m([0-9][ -]?){12,18}[0-9]\M';
$$;

create function public.create_team_request(p_question uuid, p_route uuid, p_shared_question text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  saved_question mastermind_private.project_questions%rowtype;
  route public.project_request_routes%rowtype;
  req public.team_requests%rowtype;
  cleaned text := btrim(regexp_replace(p_shared_question, '[[:space:]]+', ' ', 'g'));
begin
  select * into saved_question from mastermind_private.project_questions
    where id = p_question and author_id = actor and outcome = 'gap' for update;
  if not found or not mastermind_private.can_open_shared_project(saved_question.project_id, actor) then
    return jsonb_build_object('state', 'not_found');
  end if;
  if cleaned is null or char_length(cleaned) not between 1 and 2000 or cleaned ~ '[[:cntrl:]]' then
    return jsonb_build_object('state', 'invalid');
  end if;
  if mastermind_private.has_sensitive_handoff_text(cleaned) then
    return jsonb_build_object('state', 'sensitive_text');
  end if;

  -- Routes serialize pending deduplication across different receipts for the sender.
  select * into route from public.project_request_routes
    where id = p_route and project_id = saved_question.project_id for update;
  if not found or not mastermind_private.team_permission(route.sending_team_id, actor) then
    return jsonb_build_object('state', 'not_found');
  end if;
  select r.* into req from mastermind_private.question_request_links link
    join public.team_requests r on r.id = link.request_id where link.question_id = p_question;
  if found then
    if req.route_id <> p_route or req.question <> cleaned then
      return jsonb_build_object('state', 'handoff_conflict');
    end if;
    return jsonb_build_object('state', 'ok', 'request', public.get_team_request(req.id));
  end if;
  if not route.active then return jsonb_build_object('state', 'not_found'); end if;

  select r.* into req from public.team_requests r where r.route_id = route.id and r.requester_id = actor
    and r.question = cleaned and not exists (select 1 from public.team_request_replies x where x.request_id = r.id)
    order by r.created_at desc, r.id desc limit 1 for update;
  -- A reply may have committed while the candidate's row lock was blocked.
  if req.id is null or exists (select 1 from public.team_request_replies x where x.request_id = req.id) then
    insert into public.team_requests (route_id, requester_id, question, shared_context)
      values (route.id, actor, cleaned, route.shared_context) returning * into req;
  end if;
  insert into mastermind_private.question_request_links (question_id, request_id) values (p_question, req.id);
  return jsonb_build_object('state', 'ok', 'request', public.get_team_request(req.id));
end;
$$;

create function public.update_team_request(p_request uuid, p_action text, p_version integer, p_body text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  req public.team_requests%rowtype;
  route public.project_request_routes%rowtype;
  latest public.team_request_replies%rowtype;
  cleaned text := btrim(replace(p_body, E'\r\n', E'\n'), E' \r\n\t');
begin
  -- Check visibility before taking a row lock on a request. Recheck after waiting.
  if not exists (select 1 from public.team_requests r join public.project_request_routes rt on rt.id = r.route_id
      where r.id = p_request and mastermind_private.can_read_team_request(rt, actor)) then
    return jsonb_build_object('state', 'not_found');
  end if;
  select * into req from public.team_requests where id = p_request for update;
  select * into route from public.project_request_routes where id = req.route_id;
  if not found or not mastermind_private.can_read_team_request(route, actor) then
    return jsonb_build_object('state', 'not_found');
  end if;
  if not mastermind_private.team_permission(route.receiving_team_id, actor) then
    return jsonb_build_object('state', 'forbidden');
  end if;
  select * into latest from public.team_request_replies where request_id = req.id order by version desc limit 1;

  if p_action = 'review' and p_version is null and p_body is null then
    if latest.version is not null then return jsonb_build_object('state', 'reply_conflict'); end if;
    if req.reviewed_at is null then
      update public.team_requests set reviewed_at = clock_timestamp(), reviewer_id = actor where id = req.id;
    end if;
  elsif p_action in ('reply', 'revise') then
    if (p_action = 'reply' and (p_version is not null or latest.version is not null)) or
        (p_action = 'revise' and (p_version is null or p_version is distinct from latest.version)) then
      return jsonb_build_object('state', 'reply_conflict');
    end if;
    if cleaned is null or char_length(cleaned) not between 1 and 6000 or cleaned !~ '[^[:space:]]'
        or translate(cleaned, E'\n\t', '') ~ '[[:cntrl:]]' then
      return jsonb_build_object('state', 'invalid');
    end if;
    if mastermind_private.has_sensitive_handoff_text(cleaned) then
      return jsonb_build_object('state', 'sensitive_text');
    end if;
    if p_action = 'revise' and latest.body = cleaned then return jsonb_build_object('state', 'unchanged'); end if;
    insert into public.team_request_replies(request_id, version, body, author_id)
      values (req.id, coalesce(latest.version, 0) + 1, cleaned, actor);
  elsif p_action in ('approve', 'withdraw') and p_body is null then
    if not mastermind_private.team_permission(route.receiving_team_id, actor, true) then
      return jsonb_build_object('state', 'forbidden');
    end if;
    if p_version is null or p_version is distinct from latest.version then
      return jsonb_build_object('state', 'reply_conflict');
    end if;
    if p_action = 'approve' then
      if exists (select 1 from public.team_reply_approvals where request_id = req.id and version = p_version and withdrawn_at is not null) then
        return jsonb_build_object('state', 'approval_withdrawn');
      end if;
      insert into public.team_reply_approvals (request_id, version, approver_id, audience_project_id,
        audience_sending_team_id, audience_receiving_team_id)
        values (req.id, p_version, actor, route.project_id, route.sending_team_id, route.receiving_team_id)
        on conflict (request_id, version) do nothing;
    else
      update public.team_reply_approvals set withdrawn_at = coalesce(withdrawn_at, clock_timestamp()), withdrawn_by = coalesce(withdrawn_by, actor)
        where request_id = req.id and version = p_version;
      if not found then return jsonb_build_object('state', 'approval_missing'); end if;
    end if;
  else
    return jsonb_build_object('state', 'invalid');
  end if;
  return jsonb_build_object('state', 'ok', 'request', public.get_team_request(req.id));
end;
$$;

revoke all on function mastermind_private.can_open_shared_project(uuid, uuid),
  mastermind_private.team_permission(uuid, uuid, boolean),
  mastermind_private.can_read_team_request(public.project_request_routes, uuid),
  mastermind_private.team_request_summary(public.team_requests, public.project_request_routes, uuid, integer),
  mastermind_private.has_sensitive_handoff_text(text) from public, anon, authenticated;
revoke all on function public.team_request_options(uuid), public.list_team_requests(uuid, text, uuid),
  public.get_team_request(uuid), public.create_team_request(uuid, uuid, text),
  public.update_team_request(uuid, text, integer, text) from public, anon, authenticated;
grant execute on function public.team_request_options(uuid), public.list_team_requests(uuid, text, uuid),
  public.get_team_request(uuid), public.create_team_request(uuid, uuid, text),
  public.update_team_request(uuid, text, integer, text) to authenticated;
