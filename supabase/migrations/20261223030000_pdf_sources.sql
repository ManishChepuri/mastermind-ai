-- Keep PDF originals private and commit the extracted, searchable version atomically.
alter table public.project_documents drop constraint project_documents_source_format_check;
alter table public.project_documents add constraint project_documents_source_format_check
  check (source_format in ('text', 'markdown', 'pdf'));
alter policy creator_can_ingest_document on public.project_documents with check (source_format <> 'pdf' and exists (
  select 1 from public.projects p where p.id = project_documents.project_id and p.creator_id = (select auth.uid())
));

create table mastermind_private.original_pdf_sources (
  document_id uuid primary key references public.project_documents(id) on delete cascade,
  content bytea not null check (octet_length(content) between 1 and 262144),
  content_hash bytea not null generated always as (sha256(content)) stored
);
alter table mastermind_private.original_pdf_sources enable row level security;
revoke all on mastermind_private.original_pdf_sources from public, anon, authenticated;

create function public.ingest_pdf_source(p_project uuid, p_title text, p_text text, p_base64 text, p_policy boolean)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  inserted public.project_documents%rowtype;
  original bytea;
begin
  if not exists (select 1 from public.projects p join public.organization_members m on m.organization_id = p.organization_id
      and m.user_id = auth.uid() and m.active where p.id = p_project and p.creator_id = auth.uid()) then
    return jsonb_build_object('state', 'forbidden');
  end if;
  if p_base64 is null or length(p_base64) > 349528 then return jsonb_build_object('state', 'invalid'); end if;
  original := decode(p_base64, 'base64');
  if octet_length(original) > 262144 or substring(original for 5) <> convert_to('%PDF-', 'UTF8') then
    return jsonb_build_object('state', 'invalid');
  end if;
  insert into public.project_documents (project_id, title, content, source_format, is_policy)
    values (p_project, p_title, p_text, 'pdf', p_policy) returning * into inserted;
  insert into mastermind_private.original_pdf_sources(document_id, content) values (inserted.id, original);
  return jsonb_build_object('state', 'ok', 'source', jsonb_build_object('id', inserted.id, 'project_id', inserted.project_id, 'title', inserted.title));
exception when unique_violation then return jsonb_build_object('state', 'exists');
  when check_violation or invalid_parameter_value then return jsonb_build_object('state', 'invalid');
end;
$$;
revoke all on function public.ingest_pdf_source(uuid, text, text, text, boolean) from public, anon, authenticated, service_role;
grant execute on function public.ingest_pdf_source(uuid, text, text, text, boolean) to authenticated;
