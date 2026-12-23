-- The verified directory may suggest a handoff only for a topic configured by an operator.
-- Selected scope does not grant membership or permission to read evidence.
alter table public.project_request_routes add column topic text check (topic ~ '^[a-z][a-z0-9_]{1,63}$'),
  add column selected boolean not null default true,
  add column automatic_handoff boolean not null default false;
grant update (topic, selected, automatic_handoff) on public.project_request_routes to service_role;

create function public.project_retrieval_routes(p_project uuid, p_question text)
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object('shareable', not mastermind_private.has_sensitive_handoff_text(p_question)
       and p_question !~ E'[\\x01-\\x08\\x0b-\\x1f\\x7f]',
    'routes', coalesce((select jsonb_agg(jsonb_build_object('id', r.id, 'topic', r.topic, 'selected', r.selected,
      'automatic', r.automatic_handoff, 'team', t.name, 'team_id', t.id) order by r.id) from public.project_request_routes r
      join public.teams t on t.id = r.receiving_team_id
      where r.project_id = p_project and r.active and r.topic is not null
        and mastermind_private.can_open_shared_project(p_project, auth.uid())
        and mastermind_private.team_permission(r.sending_team_id, auth.uid())), '[]'::jsonb));
$$;

-- One private retrieval receipt per existing question lease. Its answer is rendered from
-- current exact spans only, and non-answer decision codes contain no source data.
alter table mastermind_private.project_questions add column retrieval jsonb,
  add column allow_handoff boolean not null default false;
grant insert (allow_handoff) on mastermind_private.project_questions to authenticated;

create function public.read_project_retrievals(p_project uuid, p_id uuid)
returns jsonb language sql stable security invoker set search_path = '' as $$
  select coalesce(jsonb_object_agg(id, retrieval), '{}'::jsonb) from (
    select id, retrieval from mastermind_private.project_questions
      where project_id = p_project and author_id = auth.uid() and outcome is not null
        and (p_id is null or id = p_id)
      order by created_at desc, id desc limit 50
  ) history where retrieval is not null;
$$;

-- Keep the existing request insertion primitive (and any AFTER INSERT Jira outbox
-- trigger) as the only request creation path, including consented automatic sends.
alter function public.create_team_request(uuid, uuid, text) rename to create_team_request_internal;
revoke all on function public.create_team_request_internal(uuid, uuid, text) from public, anon, authenticated, service_role;

create function public.create_team_request(p_question uuid, p_route uuid, p_shared_question text)
returns jsonb language plpgsql security definer set search_path = '' as $$
begin
  if not exists (select 1 from mastermind_private.project_questions q where q.id = p_question and q.author_id = auth.uid()
      and (q.retrieval is null or (q.retrieval->>'decision' = 'handoff_available' and q.retrieval->>'route_id' = p_route::text))) then
    return jsonb_build_object('state', 'not_found');
  end if;
  if exists (select 1 from mastermind_private.project_questions q where q.id = p_question and q.retrieval is not null)
      and not exists (select 1 from public.project_request_routes r where r.id = p_route and r.selected and r.topic is not null) then
    return jsonb_build_object('state', 'not_found');
  end if;
  return public.create_team_request_internal(p_question, p_route, p_shared_question);
end;
$$;

create function public.finish_project_retrieval(p_id uuid, p_lease uuid, p_result jsonb, p_auto boolean, p_expected jsonb)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  q mastermind_private.project_questions%rowtype;
  route public.project_request_routes%rowtype;
  handoff jsonb;
  decision text := p_result->>'decision';
  route_id uuid := (p_result->>'route_id')::uuid;
  cleaned text;
  actor uuid := auth.uid();
begin
  if decision is null or decision not in ('answer', 'clarify', 'conflict', 'access', 'outside_scope', 'handoff_available')
      or octet_length(p_result::text) > 8192 then return null; end if;
  select * into q from mastermind_private.project_questions where id = p_id and author_id = actor and outcome is null
    and lease_id = p_lease and lease_until > clock_timestamp() for update;
  if not found or not exists (select 1 from public.projects p join public.organization_members om
      on om.organization_id = p.organization_id and om.user_id = actor and om.active where p.id = q.project_id
        and (p.creator_id = actor or mastermind_private.can_open_shared_project(p.id, actor))) then return null; end if;

  if decision = 'handoff_available' then
    select * into route from public.project_request_routes r where r.id = route_id and r.project_id = q.project_id
      and r.active and r.selected and r.topic is not null for update;
    if not found or not mastermind_private.can_open_shared_project(q.project_id, actor)
        or not mastermind_private.team_permission(route.sending_team_id, actor) then return null; end if;
  end if;

  if decision <> 'access' and p_expected is distinct from (
    select coalesce(jsonb_agg(k.id::text || '-' || k.revision order by k.id), '[]'::jsonb)
    from mastermind_private.current_knowledge k where k.project_id = q.project_id and mastermind_private.can_read_knowledge(k)
  ) then return null; end if;

  -- The legacy receipt remains a lease/history anchor, with no legacy document locator.
  -- A failure in the send subtransaction restores the lease rather than finishing a false handoff.
  begin
    update mastermind_private.project_questions set outcome = 'gap', lease_id = null, lease_until = null,
      retrieval = p_result where id = q.id;
    if p_auto and q.allow_handoff and decision = 'handoff_available' and route.automatic_handoff then
      cleaned := btrim(regexp_replace(q.question, '[[:space:]]+', ' ', 'g'));
      handoff := public.create_team_request_internal(q.id, route.id, cleaned);
      if handoff->>'state' is distinct from 'ok' then raise sqlstate 'MM001'; end if;
      p_result := jsonb_build_object('decision', 'routed');
      update mastermind_private.project_questions set retrieval = p_result where id = q.id;
    end if;
  exception when sqlstate 'MM001' then
    return null;
  end;
  return p_result;
end;
$$;

revoke all on function public.project_retrieval_routes(uuid, text), public.read_project_retrievals(uuid, uuid),
  public.create_team_request(uuid, uuid, text), public.finish_project_retrieval(uuid, uuid, jsonb, boolean, jsonb)
  from public, anon, authenticated, service_role;
grant execute on function public.project_retrieval_routes(uuid, text), public.read_project_retrievals(uuid, uuid),
  public.create_team_request(uuid, uuid, text), public.finish_project_retrieval(uuid, uuid, jsonb, boolean, jsonb) to authenticated;
