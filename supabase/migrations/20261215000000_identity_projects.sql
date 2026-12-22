-- Live workspace foundation. Demo workspace data is intentionally separate.
create table public.organizations (
  id uuid primary key default gen_random_uuid(),
  name text not null check (length(trim(name)) > 0),
  created_at timestamptz not null default now()
);

create table public.organization_members (
  organization_id uuid not null references public.organizations(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  role text not null default 'member' check (role in ('member', 'admin')),
  active boolean not null default true,
  created_at timestamptz not null default now(),
  primary key (organization_id, user_id)
);

create table public.projects (
  id uuid primary key default gen_random_uuid(),
  organization_id uuid not null references public.organizations(id) on delete cascade,
  creator_id uuid not null,
  name text not null check (length(trim(name)) > 0),
  external_reference text,
  visibility text not null default 'private' check (visibility in ('private', 'shared')),
  created_at timestamptz not null default now(),
  unique (organization_id, id),
  foreign key (organization_id, creator_id)
    references public.organization_members(organization_id, user_id)
);

create table public.project_members (
  organization_id uuid not null,
  project_id uuid not null,
  user_id uuid not null,
  created_at timestamptz not null default now(),
  primary key (project_id, user_id),
  foreign key (organization_id, project_id)
    references public.projects(organization_id, id) on delete cascade,
  foreign key (organization_id, user_id)
    references public.organization_members(organization_id, user_id) on delete cascade
);

create index organization_members_user_idx on public.organization_members(user_id, organization_id);
create index project_members_user_idx on public.project_members(user_id, project_id);

alter table public.organizations enable row level security;
alter table public.organization_members enable row level security;
alter table public.projects enable row level security;
alter table public.project_members enable row level security;

-- Grants are read-only: provisioning and sharing are trusted administrative actions,
-- not client-controlled role or membership writes.
revoke all on public.organizations, public.organization_members, public.projects, public.project_members from anon, authenticated;
grant select on public.organizations, public.organization_members, public.projects, public.project_members to authenticated;
grant all on public.organizations, public.organization_members, public.projects, public.project_members to service_role;

create policy own_active_organization_membership on public.organization_members
  for select to authenticated using (user_id = (select auth.uid()) and active);

create policy own_project_membership on public.project_members
  for select to authenticated using (user_id = (select auth.uid()));

create policy member_organizations on public.organizations
  for select to authenticated using (
    exists (select 1 from public.organization_members m
      where m.organization_id = organizations.id and m.user_id = (select auth.uid()) and m.active)
  );

create policy visible_projects on public.projects
  for select to authenticated using (
    exists (select 1 from public.organization_members m
      where m.organization_id = projects.organization_id and m.user_id = (select auth.uid()) and m.active)
    and (
      creator_id = (select auth.uid())
      or (visibility = 'shared' and exists (
        select 1 from public.project_members pm
        where pm.project_id = projects.id and pm.organization_id = projects.organization_id
          and pm.user_id = (select auth.uid())
      ))
    )
  );
