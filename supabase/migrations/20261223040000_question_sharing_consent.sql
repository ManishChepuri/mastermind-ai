-- A retry must not be able to change sharing consent on an existing submission.
drop function public.claim_project_question(uuid, uuid, text, uuid);
create function public.claim_project_question(p_project uuid, p_key uuid, p_question text, p_lease uuid,
                                                p_allow_handoff boolean default false)
returns jsonb language plpgsql security invoker set search_path = '' as $$
declare
  saved mastermind_private.project_questions%rowtype;
  has_source boolean;
begin
  insert into mastermind_private.project_questions (project_id, idempotency_key, question, allow_handoff)
    values (p_project, p_key, p_question, p_allow_handoff)
    on conflict (project_id, author_id, idempotency_key) do nothing;

  select * into strict saved from mastermind_private.project_questions
    where project_id = p_project and author_id = (select auth.uid()) and idempotency_key = p_key for update;

  if saved.question <> p_question or saved.allow_handoff is distinct from p_allow_handoff then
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

  update mastermind_private.project_questions set lease_id = p_lease, lease_until = clock_timestamp() + interval '60 seconds'
    where id = saved.id;
  return jsonb_build_object('state', 'claimed', 'id', saved.id, 'created_at', saved.created_at);
end;
$$;
revoke all on function public.claim_project_question(uuid, uuid, text, uuid, boolean) from public, anon, service_role;
grant execute on function public.claim_project_question(uuid, uuid, text, uuid, boolean) to authenticated;
