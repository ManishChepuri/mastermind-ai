-- An operator explicitly enrolls one fictional organization and its shared personas.
create table mastermind_private.public_pilot (
  organization_id uuid primary key references public.organizations(id) on delete restrict,
  singleton boolean not null unique default true check (singleton),
  seed_document_id uuid not null references public.project_documents(id) on delete restrict,
  reset_started_at timestamptz,
  reset_phase text check (reset_phase in ('draining', 'cleared', 'rebuilding')),
  last_reset_day date,
  check ((reset_started_at is null) = (reset_phase is null))
);

create table mastermind_private.pilot_personas (
  organization_id uuid not null references mastermind_private.public_pilot(organization_id) on delete cascade,
  persona text not null check (persona in ('alex', 'jordan', 'priya')),
  user_id uuid not null unique,
  primary key (organization_id, persona),
  foreign key (organization_id, user_id) references public.organization_members(organization_id, user_id) on delete cascade
);

create table mastermind_private.pilot_sessions (
  session_id uuid primary key,
  user_id uuid not null references mastermind_private.pilot_personas(user_id) on delete cascade,
  visitor_id uuid not null,
  created_at timestamptz not null default clock_timestamp()
);

create table mastermind_private.pilot_daily_usage (
  utc_day date not null,
  kind text not null check (kind in ('question', 'upload', 'jira')),
  bucket uuid not null,
  used integer not null check (used > 0),
  primary key (utc_day, kind, bucket)
);

-- This outlives the disposable request. A lost response must remain discoverable by its exact label.
create table mastermind_private.pilot_jira_archive (
  request_id uuid primary key,
  organization_id uuid not null references mastermind_private.public_pilot(organization_id) on delete cascade,
  mode text not null,
  origin text not null,
  project_key text not null,
  issue_type_id text not null,
  issue_id text,
  created_at timestamptz not null default clock_timestamp(),
  checked_at timestamptz,
  labeled_at timestamptz
);

alter table mastermind_private.public_pilot enable row level security;
alter table mastermind_private.pilot_personas enable row level security;
alter table mastermind_private.pilot_sessions enable row level security;
alter table mastermind_private.pilot_daily_usage enable row level security;
alter table mastermind_private.pilot_jira_archive enable row level security;
revoke all on mastermind_private.public_pilot, mastermind_private.pilot_personas, mastermind_private.pilot_sessions,
  mastermind_private.pilot_daily_usage, mastermind_private.pilot_jira_archive from public, anon, authenticated, service_role;

-- PostgREST sets this transaction-local claim after verifying the Supabase token.
create function mastermind_private.pilot_session_id()
returns uuid language sql stable set search_path = '' as $$
  select (nullif(current_setting('request.jwt.claims', true), '')::jsonb ->> 'session_id')::uuid;
$$;

create function public.register_pilot_session(p_persona text, p_visitor uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  sid uuid := mastermind_private.pilot_session_id();
begin
  if actor is null or sid is null or p_visitor is null or p_visitor = '00000000-0000-0000-0000-000000000000' then
    return false;
  end if;
  if not exists (
    select 1 from mastermind_private.pilot_personas pp
    join mastermind_private.public_pilot c using (organization_id)
    join public.organization_members m on m.organization_id = pp.organization_id and m.user_id = pp.user_id
    where pp.persona = p_persona and pp.user_id = actor and m.active and c.reset_phase is null
  ) then return false; end if;
  insert into mastermind_private.pilot_sessions (session_id, user_id, visitor_id)
    values (sid, actor, p_visitor) on conflict (session_id) do nothing;
  return exists (select 1 from mastermind_private.pilot_sessions s
    where s.session_id = sid and s.user_id = actor and s.visitor_id = p_visitor);
end;
$$;
revoke all on function public.register_pilot_session(text, uuid) from public, anon, authenticated, service_role;
grant execute on function public.register_pilot_session(text, uuid) to authenticated;

create function mastermind_private.pilot_bucket(p_actor uuid)
returns uuid language sql stable set search_path = '' as $$
  select coalesce((select s.visitor_id from mastermind_private.pilot_sessions s
    where s.session_id = mastermind_private.pilot_session_id() and s.user_id = p_actor), p_actor);
$$;

-- The one configured row serializes admission. No lock is held across any provider request.
create function mastermind_private.reserve_pilot_usage(p_org uuid, p_kind text, p_bucket uuid)
returns text language plpgsql set search_path = '' as $$
declare
  status text;
  global_bucket constant uuid := '00000000-0000-0000-0000-000000000000';
  today date := (clock_timestamp() at time zone 'UTC')::date;
  per_visitor integer;
  overall integer;
begin
  -- Deny immediately during cleanup, before contending on the reset lock while holding a user row lock.
  select c.reset_phase into status from mastermind_private.public_pilot c where c.organization_id = p_org;
  if not found then return 'allowed'; end if;
  if status is not null then return 'pilot_reset'; end if;
  select c.reset_phase into status from mastermind_private.public_pilot c where c.organization_id = p_org for update;
  if status is not null then return 'pilot_reset'; end if;
  case p_kind
    when 'question' then per_visitor := 6; overall := 30;
    when 'upload' then per_visitor := 2; overall := 8;
    when 'jira' then per_visitor := 1; overall := 4;
    else raise exception 'Unknown pilot quota';
  end case;
  if p_bucket is null or p_bucket = global_bucket or exists (
    select 1 from mastermind_private.pilot_daily_usage u where u.utc_day = today and u.kind = p_kind
      and ((u.bucket = global_bucket and u.used >= overall) or (u.bucket = p_bucket and u.used >= per_visitor))
  ) then return 'pilot_daily_limit'; end if;
  insert into mastermind_private.pilot_daily_usage (utc_day, kind, bucket, used)
    values (today, p_kind, global_bucket, 1), (today, p_kind, p_bucket, 1)
    on conflict (utc_day, kind, bucket) do update set used = pilot_daily_usage.used + 1;
  return 'allowed';
end;
$$;

create function mastermind_private.admit_pilot_project_write()
returns trigger language plpgsql security definer set search_path = '' as $$
declare
  org uuid;
  status text;
  kind text;
  actor uuid;
  project_ref uuid;
begin
  if tg_table_name = 'project_questions' then
    if new.lease_id is null or new.lease_id is not distinct from old.lease_id then return new; end if;
    kind := 'question';
    actor := new.author_id;
    project_ref := new.project_id;
  else
    kind := 'upload';
    actor := auth.uid();
    if tg_table_name = 'team_reply_approvals' then project_ref := new.audience_project_id;
    else project_ref := new.project_id; end if;
  end if;
  -- Bootstrap source creation uses trusted SQL, not an authenticated visitor session.
  if actor is null and kind = 'upload' then return new; end if;
  select p.organization_id into org from public.projects p where p.id = project_ref;
  status := mastermind_private.reserve_pilot_usage(org, kind, mastermind_private.pilot_bucket(actor));
  if status = 'pilot_reset' then raise sqlstate 'PT503' using message = 'pilot_reset'; end if;
  if status = 'pilot_daily_limit' then raise sqlstate 'PT429' using message = 'pilot_daily_limit'; end if;
  return new;
end;
$$;
create trigger pilot_question_quota before update of lease_id on mastermind_private.project_questions
  for each row execute function mastermind_private.admit_pilot_project_write();
create trigger pilot_upload_quota before insert on public.project_documents
  for each row execute function mastermind_private.admit_pilot_project_write();
-- Approval produces an indexed source too. Replaying an existing approval spends no quota.
create trigger pilot_approval_quota after insert on public.team_reply_approvals
  for each row execute function mastermind_private.admit_pilot_project_write();

alter table mastermind_private.jira_deliveries add column pilot_visitor_id uuid;
create function mastermind_private.capture_jira_pilot_visitor()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  select mastermind_private.pilot_bucket(r.requester_id) into new.pilot_visitor_id
    from public.team_requests r join public.project_request_routes rt on rt.id = r.route_id
    join mastermind_private.public_pilot c on c.organization_id = rt.organization_id
    where r.id = new.request_id;
  return new;
end;
$$;
create trigger jira_capture_pilot_visitor before insert on mastermind_private.jira_deliveries
  for each row execute function mastermind_private.capture_jira_pilot_visitor();

create or replace function public.begin_jira_create(p_request uuid, p_lease uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
  j mastermind_private.jira_deliveries%rowtype;
  org uuid;
  actor uuid;
  admission text;
begin
  select * into j from mastermind_private.jira_deliveries where request_id = p_request and lease = p_lease
    and lease_until > clock_timestamp() + interval '15 seconds' and state = 'queued' for update;
  if not found then return false; end if;
  if not mastermind_private.jira_destination_current(j, true) then
    update mastermind_private.jira_deliveries set state = 'failed', problem = 'destination_changed',
      observed_at = clock_timestamp(), lease = null, lease_until = null where request_id = p_request;
    return false;
  end if;
  select rt.organization_id, r.requester_id into org, actor from public.team_requests r
    join public.project_request_routes rt on rt.id = r.route_id where r.id = p_request;
  admission := mastermind_private.reserve_pilot_usage(org, 'jira', coalesce(j.pilot_visitor_id, actor));
  if admission = 'pilot_reset' then
    update mastermind_private.jira_deliveries set lease = null, lease_until = null,
      next_at = clock_timestamp() + interval '1 minute' where request_id = p_request;
    return false;
  elsif admission = 'pilot_daily_limit' then
    update mastermind_private.jira_deliveries set state = 'failed', problem = 'rate_limited',
      observed_at = clock_timestamp(), lease = null, lease_until = null where request_id = p_request;
    return false;
  end if;
  insert into mastermind_private.pilot_jira_archive (request_id, organization_id, mode, origin, project_key, issue_type_id)
    select p_request, org, j.mode, j.origin, j.project_key, j.issue_type_id from mastermind_private.public_pilot c
    where c.organization_id = org on conflict (request_id) do nothing;
  update mastermind_private.jira_deliveries set state = 'creating' where request_id = p_request;
  return true;
end;
$$;

create function mastermind_private.capture_pilot_issue()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  if new.issue_id is not null and new.issue_id is distinct from old.issue_id then
    update mastermind_private.pilot_jira_archive set issue_id = new.issue_id where request_id = new.request_id and issue_id is null;
  end if;
  return new;
end;
$$;
create trigger jira_capture_pilot_issue after update of issue_id on mastermind_private.jira_deliveries
  for each row execute function mastermind_private.capture_pilot_issue();

revoke all on function mastermind_private.pilot_session_id(), mastermind_private.pilot_bucket(uuid),
  mastermind_private.reserve_pilot_usage(uuid, text, uuid),
  mastermind_private.admit_pilot_project_write(), mastermind_private.capture_jira_pilot_visitor(), mastermind_private.capture_pilot_issue()
  from public, anon, authenticated, service_role;
