-- Module 14.4 themes/observations/highlights and 14.5 curation tables.
-- Additive only. Roles stay on the authenticated session; no duplicate role tables.

create table if not exists public.themes (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  theme_id text not null,
  name text not null,
  taxonomy_ver integer not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint themes_tenant_theme_ver_uidx unique (workspace_id, project_id, theme_id, taxonomy_ver)
);

create index if not exists themes_project_id_idx on public.themes (project_id);

create table if not exists public.observations (
  obs_id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  theme_id text not null,
  title text not null,
  tfidf_centroid jsonb,
  status text not null default 'active',
  lookback_days integer not null default 30,
  window_start timestamptz,
  window_end timestamptz,
  taxonomy_ver integer,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint observations_status_chk check (status in ('active', 'merged', 'archived')),
  constraint observations_lookback_chk check (lookback_days >= 1 and lookback_days <= 365)
);

create index if not exists observations_project_theme_idx
  on public.observations (project_id, theme_id, status);

create table if not exists public.observation_members (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  obs_id uuid not null references public.observations (obs_id) on delete cascade,
  feedback_id uuid not null references public.feedback_items (id) on delete cascade,
  quote_text text,
  aspect_label_id uuid,
  excluded boolean not null default false,
  created_at timestamptz not null default now(),
  constraint observation_members_obs_feedback_uidx unique (obs_id, feedback_id)
);

create index if not exists observation_members_feedback_id_idx
  on public.observation_members (feedback_id);
create index if not exists observation_members_obs_id_idx
  on public.observation_members (obs_id);

create table if not exists public.highlights (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  theme_id text not null,
  observation_id uuid references public.observations (obs_id) on delete set null,
  title text not null,
  unique_count integer,
  sentiment_split jsonb not null default '{}'::jsonb,
  period_delta jsonb not null default '{}'::jsonb,
  evidence_refs jsonb not null default '[]'::jsonb,
  window_start timestamptz,
  window_end timestamptz,
  created_at timestamptz not null default now()
);

create index if not exists highlights_project_id_idx on public.highlights (project_id);

create table if not exists public.observation_aliases (
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  old_obs_id uuid primary key,
  new_obs_id uuid not null references public.observations (obs_id) on delete cascade,
  created_at timestamptz not null default now()
);

create index if not exists observation_aliases_new_obs_id_idx
  on public.observation_aliases (new_obs_id);

create table if not exists public.observation_revisions (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  obs_id uuid not null,
  action text not null,
  before_json jsonb not null,
  after_json jsonb not null,
  actor_id uuid not null,
  reason text not null,
  created_at timestamptz not null default now()
);

create index if not exists observation_revisions_obs_id_idx
  on public.observation_revisions (obs_id, created_at desc);

drop trigger if exists themes_set_updated_at on public.themes;
create trigger themes_set_updated_at
before update on public.themes
for each row execute function module13_private.set_updated_at();

drop trigger if exists observations_set_updated_at on public.observations;
create trigger observations_set_updated_at
before update on public.observations
for each row execute function module13_private.set_updated_at();

alter table public.themes enable row level security;
alter table public.observations enable row level security;
alter table public.observation_members enable row level security;
alter table public.highlights enable row level security;
alter table public.observation_aliases enable row level security;
alter table public.observation_revisions enable row level security;
alter table public.themes force row level security;
alter table public.observations force row level security;
alter table public.observation_members force row level security;
alter table public.highlights force row level security;
alter table public.observation_aliases force row level security;
alter table public.observation_revisions force row level security;

do $$
declare
  t text;
begin
  foreach t in array array[
    'themes','observations','observation_members','highlights','observation_aliases','observation_revisions'
  ]
  loop
    execute format('drop policy if exists %I on public.%I', t || '_select', t);
    execute format('drop policy if exists %I on public.%I', t || '_insert', t);
    execute format('drop policy if exists %I on public.%I', t || '_update', t);
    execute format('drop policy if exists %I on public.%I', t || '_delete', t);
    execute format(
      'create policy %I on public.%I for select to authenticated using (module13_private.has_project_access(workspace_id, project_id))',
      t || '_select', t
    );
    execute format(
      'create policy %I on public.%I for insert to authenticated with check (module13_private.has_project_access(workspace_id, project_id))',
      t || '_insert', t
    );
    execute format(
      'create policy %I on public.%I for update to authenticated using (module13_private.has_project_access(workspace_id, project_id)) with check (module13_private.has_project_access(workspace_id, project_id))',
      t || '_update', t
    );
    execute format(
      'create policy %I on public.%I for delete to authenticated using (module13_private.has_project_access(workspace_id, project_id))',
      t || '_delete', t
    );
    execute format('revoke all on table public.%I from anon, authenticated, public', t);
    execute format('grant select, insert, update, delete on table public.%I to authenticated', t);
    execute format('grant select, insert, update, delete on table public.%I to service_role', t);
  end loop;
end $$;
