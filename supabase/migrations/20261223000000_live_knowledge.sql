-- Canonical pilot knowledge. Search is an untrusted, disposable ranking index.
alter table public.project_documents drop constraint project_documents_project_id_key;
alter table public.project_documents add column source_format text not null default 'text'
  check (source_format in ('text', 'markdown')),
  add column is_policy boolean not null default false;
grant insert (source_format, is_policy) on public.project_documents to authenticated;
-- This digest is only an upload deduplication key; canonical revisions below use SHA-256.
create unique index project_documents_dedup on public.project_documents (project_id, title, pg_catalog.md5(content));

create function mastermind_private.revision(p_value jsonb) returns text
language sql immutable strict set search_path = '' as $$
  select encode(sha256(convert_to(p_value::text, 'UTF8')), 'hex');
$$;

create function mastermind_private.project_policy_revision(p_project uuid) returns text
language sql stable set search_path = '' as $$
  select mastermind_private.revision(coalesce(jsonb_agg(jsonb_build_array(id, title, content, source_format)
      order by id), '[]'::jsonb))
  from public.project_documents where project_id = p_project and is_policy;
$$;

alter table public.team_reply_approvals add column source_id uuid not null default gen_random_uuid() unique,
  add column policy_revision text;
update public.team_reply_approvals set policy_revision = mastermind_private.project_policy_revision(audience_project_id);
alter table public.team_reply_approvals alter column policy_revision set not null;

create function mastermind_private.snapshot_approval_policy() returns trigger
language plpgsql set search_path = '' as $$
begin
  new.policy_revision := mastermind_private.project_policy_revision(new.audience_project_id);
  return new;
end;
$$;
create trigger snapshot_approval_policy before insert on public.team_reply_approvals
  for each row execute function mastermind_private.snapshot_approval_policy();

create view mastermind_private.current_knowledge as
  select d.id, d.project_id, p.organization_id, d.title, d.content,
    case when d.is_policy then 'policy' else 'document' end as kind,
    'Project workspace'::text as owner, d.source_format, d.created_at as published_at,
    null::integer as version, null::text as question, null::uuid as sending_team_id, null::uuid as receiving_team_id,
    mastermind_private.revision(jsonb_build_array(d.title, d.content, d.is_policy, d.source_format)) as revision
  from public.project_documents d join public.projects p on p.id = d.project_id
  union all
  select a.source_id, a.audience_project_id, route.organization_id,
    'Approved answer · ' || t.name, reply.body, 'approved_answer', t.name, 'text', a.approved_at, a.version, req.question,
    a.audience_sending_team_id, a.audience_receiving_team_id,
    mastermind_private.revision(jsonb_build_array(reply.body, req.question, a.approved_at, a.version, t.name,
      a.policy_revision, a.audience_project_id, a.audience_sending_team_id, a.audience_receiving_team_id))
  from public.team_reply_approvals a
  join public.team_request_replies reply using (request_id, version)
  join public.team_requests req on req.id = a.request_id
  join public.project_request_routes route on route.id = req.route_id
    and route.project_id = a.audience_project_id and route.sending_team_id = a.audience_sending_team_id
    and route.receiving_team_id = a.audience_receiving_team_id
  join public.projects p on p.id = route.project_id and p.visibility = 'shared'
  join public.teams t on t.id = a.audience_receiving_team_id
  where a.withdrawn_at is null and not exists (select 1 from public.team_request_replies newer
        where newer.request_id = a.request_id and newer.version > a.version)
    and a.policy_revision = mastermind_private.project_policy_revision(a.audience_project_id);

-- A missing receipt is pending. Receipts are scoped to exact source content and index profile.
-- Old records do not confer access, even if external deletion is delayed or fails.
create table mastermind_private.knowledge_index_receipts (
  source_id uuid not null,
  revision text not null check (revision ~ '^[0-9a-f]{64}$'),
  profile text not null check (profile ~ '^[0-9a-f]{64}$'),
  attempted_at timestamptz not null default clock_timestamp(),
  ready boolean not null,
  primary key (source_id, revision, profile)
);
alter table mastermind_private.knowledge_index_receipts enable row level security;

create function mastermind_private.can_read_knowledge(p_source mastermind_private.current_knowledge)
returns boolean language sql stable set search_path = '' as $$
  select case when p_source.kind = 'approved_answer' then
    mastermind_private.can_open_shared_project(p_source.project_id, auth.uid()) and (
      mastermind_private.team_permission(p_source.sending_team_id, auth.uid()) or
      mastermind_private.team_permission(p_source.receiving_team_id, auth.uid())
    ) else exists (
      select 1 from public.projects p join public.organization_members m on m.organization_id = p.organization_id
      where p.id = p_source.project_id and m.active and m.user_id = auth.uid()
        and (p.creator_id = auth.uid() or (p.visibility = 'shared' and exists (
          select 1 from public.project_members pm where pm.project_id = p.id and pm.user_id = auth.uid()
        )))
    ) end;
$$;

-- Direct callers get only the same current, visible content as the API. Omit the originating
-- question of an approved response: that text is for indexing, not general source reads.
create function public.read_live_knowledge(p_project uuid, p_source uuid, p_profile text)
returns jsonb language sql stable security definer set search_path = '' as $$
  select coalesce(jsonb_agg(page.item order by page.id), '[]'::jsonb) from (
    select k.id, (to_jsonb(k) - 'sending_team_id' - 'receiving_team_id' - 'question') ||
      jsonb_build_object('index_status', case when receipt.ready then 'ready' when receipt.ready is false then 'failed'
        else 'pending' end) as item
    from mastermind_private.current_knowledge k
    left join mastermind_private.knowledge_index_receipts receipt
      on receipt.source_id = k.id and receipt.revision = k.revision and receipt.profile = p_profile
    where (p_project is null or k.project_id = p_project) and (p_source is null or k.id = p_source)
      and (p_project is not null or p_source is not null) and mastermind_private.can_read_knowledge(k)
    order by k.id limit 65
  ) page;
$$;

create function public.read_knowledge_index_jobs(p_profile text, p_limit integer default 10)
returns jsonb language sql stable security definer set search_path = '' as $$
  select coalesce(jsonb_agg(item), '[]'::jsonb) from (
    select to_jsonb(k) - 'sending_team_id' - 'receiving_team_id' as item
    from mastermind_private.current_knowledge k
    left join mastermind_private.knowledge_index_receipts receipt
      on receipt.source_id = k.id and receipt.revision = k.revision and receipt.profile = p_profile
    where receipt.ready is distinct from true
    order by receipt.attempted_at nulls first, k.published_at, k.id limit greatest(1, least(p_limit, 20))
  ) jobs;
$$;

create function public.record_knowledge_index_job(p_source uuid, p_revision text, p_profile text, p_ready boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
  insert into mastermind_private.knowledge_index_receipts (source_id, revision, profile, ready)
    select p_source, p_revision, p_profile, p_ready from mastermind_private.current_knowledge k
    where k.id = p_source and k.revision = p_revision
  on conflict (source_id, revision, profile) do update set
    attempted_at = clock_timestamp(), ready = excluded.ready or knowledge_index_receipts.ready;
  return found;
end;
$$;

revoke all on function mastermind_private.revision(jsonb), mastermind_private.project_policy_revision(uuid),
  mastermind_private.snapshot_approval_policy(), mastermind_private.can_read_knowledge(mastermind_private.current_knowledge),
  public.read_live_knowledge(uuid, uuid, text), public.read_knowledge_index_jobs(text, integer),
  public.record_knowledge_index_job(uuid, text, text, boolean) from public, anon, authenticated, service_role;
grant execute on function public.read_live_knowledge(uuid, uuid, text) to authenticated;
grant execute on function public.read_knowledge_index_jobs(text, integer),
  public.record_knowledge_index_job(uuid, text, text, boolean) to service_role;
