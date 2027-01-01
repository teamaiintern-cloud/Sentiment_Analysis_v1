-- Module 13.5 additive columns + Module 14.3 hybrid routing tables.
-- Does not drop data. Does not create 14.4/14.5 observation tables.

alter table public.product_returns
  add column if not exists feedback_id uuid references public.feedback_items (id) on delete set null;
alter table public.product_returns
  add column if not exists comment_redacted text;

create index if not exists product_returns_feedback_id_idx
  on public.product_returns (feedback_id);

alter table public.aspect_labels drop constraint if exists aspect_labels_tier_chk;
alter table public.aspect_labels
  add constraint aspect_labels_tier_chk check (tier in ('SPACY', 'LLM'));

create table if not exists public.tenant_threshold_configs (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  tau numeric(5,4) not null default 0.80,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint tenant_threshold_configs_tau_chk check (tau >= 0 and tau <= 1),
  constraint tenant_threshold_configs_tenant_uidx unique (workspace_id, project_id)
);

create table if not exists public.classification_jobs (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  feedback_id uuid not null references public.feedback_items (id) on delete cascade,
  taxonomy_ver integer not null,
  job_key text not null,
  status text not null default 'PENDING',
  tier text,
  confidence numeric(5,4),
  flags_json jsonb not null default '[]'::jsonb,
  error_reason text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint classification_jobs_status_chk check (
    status in ('PENDING', 'TAGGED_LOCAL', 'TAGGED_LLM', 'REVIEW_REQUIRED', 'FAILED', 'HUMAN_REVIEWED')
  ),
  constraint classification_jobs_job_key_uidx unique (workspace_id, job_key)
);

create index if not exists classification_jobs_feedback_id_idx
  on public.classification_jobs (feedback_id);
create index if not exists classification_jobs_project_status_idx
  on public.classification_jobs (project_id, status);

create table if not exists public.model_routing_telemetry (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  job_id uuid references public.classification_jobs (id) on delete cascade,
  feedback_id uuid not null references public.feedback_items (id) on delete cascade,
  tier text not null,
  confidence numeric(5,4),
  flags_json jsonb not null default '[]'::jsonb,
  latency_ms integer,
  provider text,
  model text,
  prompt_tokens integer,
  completion_tokens integer,
  cost_usd numeric(12,6),
  created_at timestamptz not null default now()
);

create index if not exists model_routing_telemetry_feedback_id_idx
  on public.model_routing_telemetry (feedback_id);
create index if not exists model_routing_telemetry_job_id_idx
  on public.model_routing_telemetry (job_id);

drop trigger if exists tenant_threshold_configs_set_updated_at on public.tenant_threshold_configs;
create trigger tenant_threshold_configs_set_updated_at
before update on public.tenant_threshold_configs
for each row execute function module13_private.set_updated_at();

drop trigger if exists classification_jobs_set_updated_at on public.classification_jobs;
create trigger classification_jobs_set_updated_at
before update on public.classification_jobs
for each row execute function module13_private.set_updated_at();

alter table public.tenant_threshold_configs enable row level security;
alter table public.classification_jobs enable row level security;
alter table public.model_routing_telemetry enable row level security;
alter table public.tenant_threshold_configs force row level security;
alter table public.classification_jobs force row level security;
alter table public.model_routing_telemetry force row level security;

do $$
declare
  t text;
begin
  foreach t in array array[
    'tenant_threshold_configs','classification_jobs','model_routing_telemetry'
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
