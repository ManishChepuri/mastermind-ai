-- One immutable text source per project for the first retrieval milestone.
create table public.project_documents (
  id uuid primary key default gen_random_uuid(),
  project_id uuid not null unique references public.projects(id) on delete cascade,
  title text not null check (char_length(title) between 1 and 160 and btrim(title) <> ''),
  content text not null check (char_length(content) between 1 and 8000 and btrim(content) <> ''),
  created_at timestamptz not null default now()
);

alter table public.project_documents enable row level security;
revoke all on public.project_documents from public, anon, authenticated;
grant select on public.project_documents to authenticated;
grant insert (project_id, title, content) on public.project_documents to authenticated;
grant all on public.project_documents to service_role;

-- The projects SELECT policy already requires current organization and project access.
create policy visible_project_documents on public.project_documents
  for select to authenticated using (
    exists (select 1 from public.projects p where p.id = project_documents.project_id)
  );

create policy creator_can_ingest_document on public.project_documents
  for insert to authenticated with check (
    exists (select 1 from public.projects p
            where p.id = project_documents.project_id and p.creator_id = (select auth.uid()))
  );
