-- Platform intake shares the internal inbox, not the answer reuse workflow.
create table mastermind_private.infrastructure_routes (
  route_id uuid primary key references public.project_request_routes(id) on delete cascade
);
alter table mastermind_private.infrastructure_routes enable row level security;
revoke all on mastermind_private.infrastructure_routes from public, anon, authenticated, service_role;

alter table public.team_requests
  add column kind text not null default 'question',
  add column infrastructure jsonb,
  add column intake_key uuid,
  add constraint team_request_kind check (
    (kind = 'question' and infrastructure is null and intake_key is null)
    or (kind = 'infrastructure' and infrastructure is not null and intake_key is not null)
  );
create unique index infrastructure_intake_idempotency on public.team_requests(requester_id, intake_key)
  where kind = 'infrastructure';

create function public.infrastructure_options(p_project uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
  select coalesce(jsonb_agg(jsonb_build_object('id', rt.id, 'sending_team', sender.name,
      'receiving_team', receiver.name, 'shared_context', rt.shared_context)
      order by sender.name, receiver.name, rt.id), '[]'::jsonb)
  from mastermind_private.infrastructure_routes ir
  join public.project_request_routes rt on rt.id = ir.route_id
  join public.teams sender on sender.id = rt.sending_team_id
  join public.teams receiver on receiver.id = rt.receiving_team_id
  where rt.project_id = p_project and rt.active
    and mastermind_private.can_open_shared_project(rt.project_id, auth.uid())
    and mastermind_private.team_permission(rt.sending_team_id, auth.uid());
$$;

create function public.submit_infrastructure(
  p_project uuid, p_route uuid, p_key uuid, p_purpose text, p_environment text, p_os text,
  p_cpu integer, p_memory integer, p_storage integer, p_network text, p_classification text
) returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := auth.uid();
  rt public.project_request_routes%rowtype;
  req public.team_requests%rowtype;
  purpose text := btrim(regexp_replace(p_purpose, '[[:space:]]+', ' ', 'g'));
  payload jsonb;
begin
  select * into rt from public.project_request_routes where id = p_route and project_id = p_project for share;
  if not found or not mastermind_private.can_open_shared_project(p_project, actor)
      or not mastermind_private.team_permission(rt.sending_team_id, actor) then
    return jsonb_build_object('state', 'not_found');
  end if;
  if p_key is null or purpose is null or char_length(purpose) not between 1 and 2000 or purpose ~ '[[:cntrl:]]'
      or (p_environment in ('development', 'test', 'staging', 'production')
          and p_os in ('Ubuntu Linux', 'Windows Server')
          and p_cpu between 1 and 128 and p_memory between 1 and 1024 and p_storage between 1 and 100000
          and p_network in ('Development isolated', 'Production private', 'Restricted - needs review')
          and p_classification in ('public', 'internal', 'confidential', 'restricted')) is not true then
    return jsonb_build_object('state', 'invalid');
  end if;
  if mastermind_private.has_sensitive_handoff_text(purpose) then
    return jsonb_build_object('state', 'sensitive_text');
  end if;
  payload := jsonb_build_object('purpose', purpose, 'environment', p_environment, 'os', p_os,
    'cpu', p_cpu, 'memory', p_memory, 'storage', p_storage, 'network', p_network, 'classification', p_classification);

  select * into req from public.team_requests where requester_id = actor and intake_key = p_key and kind = 'infrastructure';
  if not found then
    if not rt.active or not exists (select 1 from mastermind_private.infrastructure_routes where route_id = rt.id for share) then
      return jsonb_build_object('state', 'not_found');
    end if;
    insert into public.team_requests (route_id, requester_id, question, shared_context, kind, infrastructure, intake_key)
      values (rt.id, actor, purpose, rt.shared_context, 'infrastructure', payload, p_key)
      on conflict (requester_id, intake_key) where kind = 'infrastructure' do nothing returning * into req;
    if not found then
      select * into req from public.team_requests where requester_id = actor and intake_key = p_key and kind = 'infrastructure';
    end if;
  end if;
  if req.route_id <> rt.id or req.infrastructure <> payload then
    return jsonb_build_object('state', 'idempotency_conflict');
  end if;
  return jsonb_build_object('state', 'ok', 'request', public.get_team_request(req.id));
end;
$$;

-- Keep question deduplication and approval hints scoped to information requests.
create or replace function public.create_team_request(p_question uuid, p_route uuid, p_shared_question text)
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
    and r.kind = 'question' and r.question = cleaned and not exists (select 1 from public.team_request_replies x where x.request_id = r.id)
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

create or replace function public.get_team_request(p_request uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
  select mastermind_private.team_request_summary(req, route, auth.uid(), latest.version) || jsonb_build_object(
    'can_approve', req.kind = 'question' and mastermind_private.team_permission(route.receiving_team_id, auth.uid(), true),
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

-- The existing command still owns question approvals. Block infrastructure approvals at storage
-- too, so no alternate command or worker can turn a Platform reply into reusable knowledge.
create function mastermind_private.guard_infrastructure_approval()
returns trigger language plpgsql set search_path = '' as $$
begin
  if exists (select 1 from public.team_requests where id = new.request_id and kind = 'infrastructure') then
    raise insufficient_privilege using message = 'Infrastructure replies are not reusable';
  end if;
  return new;
end;
$$;
create trigger guard_infrastructure_approval before insert or update on public.team_reply_approvals
  for each row execute function mastermind_private.guard_infrastructure_approval();

revoke all on function mastermind_private.guard_infrastructure_approval() from public, anon, authenticated, service_role;
revoke all on function public.infrastructure_options(uuid),
  public.submit_infrastructure(uuid, uuid, uuid, text, text, text, integer, integer, integer, text, text)
  from public, anon, authenticated, service_role;
grant execute on function public.infrastructure_options(uuid),
  public.submit_infrastructure(uuid, uuid, uuid, text, text, text, integer, integer, integer, text, text) to authenticated;
