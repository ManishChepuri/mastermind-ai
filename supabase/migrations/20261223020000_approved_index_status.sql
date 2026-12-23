-- Request participants can inspect reuse status, even when they cannot open the
-- source in the project. This function returns no source identifiers or excerpts.
create function public.get_approved_index_status(p_request uuid, p_profile text)
returns jsonb language sql stable security definer set search_path = '' as $$
  select coalesce(jsonb_object_agg(approval.version::text, case
    when k.id is null then 'unavailable' when receipt.ready then 'ready'
    when receipt.ready is false then 'failed' else 'pending' end), '{}'::jsonb)
  from public.team_reply_approvals approval
  join public.team_requests req on req.id = approval.request_id
  join public.project_request_routes route on route.id = req.route_id
  left join mastermind_private.current_knowledge k on k.id = approval.source_id
  left join mastermind_private.knowledge_index_receipts receipt
    on receipt.source_id = k.id and receipt.revision = k.revision and receipt.profile = p_profile
  where req.id = p_request and mastermind_private.can_read_team_request(route, auth.uid());
$$;
revoke all on function public.get_approved_index_status(uuid, text) from public, anon, authenticated;
grant execute on function public.get_approved_index_status(uuid, text) to authenticated;
