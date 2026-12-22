-- Private, per-author history. No answer text, excerpt, or source title is stored.
create schema if not exists mastermind_private;
revoke all on schema mastermind_private from public, anon;
grant usage on schema mastermind_private to authenticated;

alter table public.project_documents add unique (project_id, id);

create table mastermind_private.project_questions (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null references public.projects(id) on delete cascade,
  author_id uuid not null default auth.uid() references auth.users(id) on delete cascade,
  idempotency_key uuid not null,
  question text not null check (char_length(question) between 1 and 2000 and question ~ '[^[:space:]]'),
  created_at timestamptz not null default now(),
  lease_id uuid,
  lease_until timestamptz,
  outcome text check (outcome in ('answer', 'gap')),
  source_id uuid,
  source_fingerprint text,
  citation_start integer,
  citation_end integer,
  unique (project_id, author_id, idempotency_key),
  foreign key (project_id, source_id) references public.project_documents(project_id, id) on delete set null (source_id),
  check ((lease_id is null) = (lease_until is null)),
  check (outcome is null or lease_id is null),
  check (
    (outcome is not distinct from 'answer' and source_fingerprint is not null
      and source_fingerprint ~ '^[0-9a-f]{64}$' and citation_start is not null and citation_end is not null
      and citation_start >= 0 and citation_end > citation_start and citation_end <= 8000)
    or (outcome is distinct from 'answer' and source_id is null and source_fingerprint is null
      and citation_start is null and citation_end is null)
  )
);

create index project_questions_history_idx on mastermind_private.project_questions
  (project_id, author_id, created_at desc, id desc) where outcome is not null;

alter table mastermind_private.project_questions enable row level security;
revoke all on mastermind_private.project_questions from public, anon, authenticated;
grant select on mastermind_private.project_questions to authenticated;
grant insert (project_id, idempotency_key, question) on mastermind_private.project_questions to authenticated;
grant update (lease_id, lease_until, outcome, source_id, source_fingerprint, citation_start, citation_end)
  on mastermind_private.project_questions to authenticated;

-- The project subquery uses its existing RLS, including live organization membership.
-- The private schema is not exposed by PostgREST. Public RPCs below all run as the caller.
create policy own_visible_project_questions on mastermind_private.project_questions
  for all to authenticated
  using (author_id = (select auth.uid()) and exists (
    select 1 from public.projects p where p.id = project_questions.project_id
  ))
  with check (author_id = (select auth.uid()) and exists (
    select 1 from public.projects p where p.id = project_questions.project_id
  ));

create function public.claim_project_question(p_project uuid, p_key uuid, p_question text, p_lease uuid)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
  saved mastermind_private.project_questions%rowtype;
  has_source boolean;
begin
  insert into mastermind_private.project_questions (project_id, idempotency_key, question)
  values (p_project, p_key, p_question)
  on conflict (project_id, author_id, idempotency_key) do nothing;

  select * into strict saved from mastermind_private.project_questions
    where project_id = p_project and author_id = (select auth.uid()) and idempotency_key = p_key
    for update;

  if saved.question <> p_question then
    return jsonb_build_object('state', 'conflict');
  elsif saved.outcome is not null then
    select exists (select 1 from public.project_documents d where d.id = saved.source_id) into has_source;
    return jsonb_build_object('state', 'finished', 'entry', jsonb_build_object(
      'id', saved.id, 'question', saved.question, 'created_at', saved.created_at, 'outcome', saved.outcome,
      'source_id', case when has_source then saved.source_id end,
      'source_fingerprint', case when has_source then saved.source_fingerprint end,
      'citation_start', case when has_source then saved.citation_start end,
      'citation_end', case when has_source then saved.citation_end end));
  elsif saved.lease_until > clock_timestamp() then
    return jsonb_build_object('state', 'busy');
  end if;

  update mastermind_private.project_questions
    set lease_id = p_lease, lease_until = clock_timestamp() + interval '60 seconds'
    where id = saved.id;
  return jsonb_build_object('state', 'claimed', 'id', saved.id, 'created_at', saved.created_at);
end;
$$;

create function public.finish_project_question(
  p_id uuid, p_lease uuid, p_outcome text, p_source uuid, p_fingerprint text, p_start integer, p_end integer
) returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  if p_outcome is null or p_outcome not in ('answer', 'gap') then return false; end if;
  update mastermind_private.project_questions q set
    outcome = p_outcome, source_id = p_source, source_fingerprint = p_fingerprint,
    citation_start = p_start, citation_end = p_end, lease_id = null, lease_until = null
    where q.id = p_id and q.lease_id = p_lease and q.lease_until > clock_timestamp() and q.outcome is null
      and (p_outcome = 'gap' or exists (select 1 from public.project_documents d
                                      where d.id = p_source and d.project_id = q.project_id));
  return found;
end;
$$;

create function public.release_project_question(p_id uuid, p_lease uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  update mastermind_private.project_questions q set lease_id = null, lease_until = null
    where q.id = p_id and q.lease_id = p_lease and q.outcome is null;
  return found;
end;
$$;

create function public.list_project_questions(p_project uuid)
returns table (id uuid, question text, created_at timestamptz, outcome text, source_id uuid,
               source_fingerprint text, citation_start integer, citation_end integer)
language sql stable security invoker set search_path = '' as $$
  select q.id, q.question, q.created_at, q.outcome, d.id,
      case when d.id is not null then q.source_fingerprint end,
      case when d.id is not null then q.citation_start end,
      case when d.id is not null then q.citation_end end
    from mastermind_private.project_questions q
    left join public.project_documents d on d.id = q.source_id
    where q.project_id = p_project and q.author_id = (select auth.uid()) and q.outcome is not null
    order by q.created_at desc, q.id desc limit 50;
$$;

revoke all on function public.claim_project_question(uuid, uuid, text, uuid),
  public.finish_project_question(uuid, uuid, text, uuid, text, integer, integer),
  public.release_project_question(uuid, uuid), public.list_project_questions(uuid) from public, anon;
grant execute on function public.claim_project_question(uuid, uuid, text, uuid),
  public.finish_project_question(uuid, uuid, text, uuid, text, integer, integer),
  public.release_project_question(uuid, uuid), public.list_project_questions(uuid) to authenticated;
