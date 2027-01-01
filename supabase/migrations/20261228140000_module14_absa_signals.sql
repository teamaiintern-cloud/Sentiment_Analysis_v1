-- Module 14.1 / 14.2 only. No 14.3 jobs, telemetry, thresholds, or 14.4/14.5 observation tables.

create table if not exists public.taxonomy_versions (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  version integer not null,
  themes_json jsonb not null,
  synonyms_json jsonb not null default '{}'::jsonb,
  regex_split_rules jsonb not null default '["but","however","although","yet","except","lekin","magar"]'::jsonb,
  exclusions_json jsonb not null default '{}'::jsonb,
  active boolean not null default false,
  effective_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint taxonomy_versions_version_chk check (version >= 1),
  constraint taxonomy_versions_tenant_version_uidx unique (workspace_id, project_id, version)
);

create unique index if not exists taxonomy_versions_one_active_uidx
  on public.taxonomy_versions (workspace_id, project_id)
  where active;

create index if not exists taxonomy_versions_project_id_idx
  on public.taxonomy_versions (project_id);

create table if not exists public.aspect_labels (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  feedback_id uuid not null references public.feedback_items (id) on delete cascade,
  taxonomy_ver integer not null,
  theme_id text not null,
  polarity text not null,
  quote_text text,
  quote_start integer,
  quote_end integer,
  tier text not null default 'SPACY',
  confidence numeric(5,4),
  model_ver text not null,
  needs_review boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint aspect_labels_polarity_chk
    check (polarity in ('positive', 'negative', 'neutral', 'mixed', 'uncertain')),
  constraint aspect_labels_tier_chk check (tier = 'SPACY'),
  constraint aspect_labels_quote_window_chk
    check (
      quote_start is null
      or quote_end is null
      or quote_end >= quote_start
    )
);

create unique index if not exists aspect_labels_idempotent_uidx
  on public.aspect_labels (workspace_id, feedback_id, taxonomy_ver, theme_id, coalesce(quote_start, -1));

create index if not exists aspect_labels_feedback_id_idx
  on public.aspect_labels (feedback_id);
create index if not exists aspect_labels_project_id_idx
  on public.aspect_labels (project_id);

create table if not exists public.label_overrides (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  target_table text not null,
  target_id uuid not null,
  old_val_json jsonb not null,
  new_val_json jsonb not null,
  reviewer_id uuid not null,
  reason text,
  created_at timestamptz not null default now(),
  constraint label_overrides_target_chk
    check (target_table in ('aspect_labels', 'signal_labels'))
);

create index if not exists label_overrides_target_idx
  on public.label_overrides (workspace_id, target_table, target_id, created_at desc);
create index if not exists label_overrides_project_id_idx
  on public.label_overrides (project_id);

create table if not exists public.signal_labels (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  feedback_id uuid not null references public.feedback_items (id) on delete cascade,
  stated_intent text not null,
  intent_conf numeric(5,4),
  inferred_tone text not null,
  entities_json jsonb not null default '[]'::jsonb,
  suggested_queue text,
  model_ver text not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint signal_labels_intent_chk
    check (stated_intent in (
      'refund_request', 'bug_report', 'billing_issue', 'delivery_delay',
      'feature_request', 'praise', 'other'
    )),
  constraint signal_labels_tone_chk
    check (inferred_tone in (
      'frustration', 'urgency', 'confusion', 'satisfaction', 'neutral', 'unknown'
    )),
  constraint signal_labels_feedback_uidx unique (workspace_id, feedback_id)
);

create index if not exists signal_labels_feedback_id_idx
  on public.signal_labels (feedback_id);
create index if not exists signal_labels_project_id_idx
  on public.signal_labels (project_id);

create table if not exists public.routing_rules (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  intent text not null,
  queue text not null,
  active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint routing_rules_intent_chk
    check (intent in (
      'refund_request', 'bug_report', 'billing_issue', 'delivery_delay',
      'feature_request', 'praise', 'other'
    )),
  constraint routing_rules_tenant_intent_uidx unique (workspace_id, project_id, intent)
);

create index if not exists routing_rules_project_id_idx
  on public.routing_rules (project_id);

create table if not exists public.routing_suggestions (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  feedback_id uuid not null references public.feedback_items (id) on delete cascade,
  intent text not null,
  suggested_queue text not null,
  status text not null default 'suggested',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint routing_suggestions_status_chk check (status = 'suggested'),
  constraint routing_suggestions_feedback_uidx unique (workspace_id, feedback_id)
);

create index if not exists routing_suggestions_feedback_id_idx
  on public.routing_suggestions (feedback_id);
create index if not exists routing_suggestions_project_id_idx
  on public.routing_suggestions (project_id);

drop trigger if exists taxonomy_versions_set_updated_at on public.taxonomy_versions;
create trigger taxonomy_versions_set_updated_at
before update on public.taxonomy_versions
for each row execute function module13_private.set_updated_at();

drop trigger if exists aspect_labels_set_updated_at on public.aspect_labels;
create trigger aspect_labels_set_updated_at
before update on public.aspect_labels
for each row execute function module13_private.set_updated_at();

drop trigger if exists signal_labels_set_updated_at on public.signal_labels;
create trigger signal_labels_set_updated_at
before update on public.signal_labels
for each row execute function module13_private.set_updated_at();

drop trigger if exists routing_rules_set_updated_at on public.routing_rules;
create trigger routing_rules_set_updated_at
before update on public.routing_rules
for each row execute function module13_private.set_updated_at();

drop trigger if exists routing_suggestions_set_updated_at on public.routing_suggestions;
create trigger routing_suggestions_set_updated_at
before update on public.routing_suggestions
for each row execute function module13_private.set_updated_at();

alter table public.taxonomy_versions enable row level security;
alter table public.aspect_labels enable row level security;
alter table public.label_overrides enable row level security;
alter table public.signal_labels enable row level security;
alter table public.routing_rules enable row level security;
alter table public.routing_suggestions enable row level security;

alter table public.taxonomy_versions force row level security;
alter table public.aspect_labels force row level security;
alter table public.label_overrides force row level security;
alter table public.signal_labels force row level security;
alter table public.routing_rules force row level security;
alter table public.routing_suggestions force row level security;

do $$
declare
  t text;
begin
  foreach t in array array[
    'taxonomy_versions','aspect_labels','label_overrides',
    'signal_labels','routing_rules','routing_suggestions'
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
    if t <> 'label_overrides' then
      execute format(
        'create policy %I on public.%I for update to authenticated using (module13_private.has_project_access(workspace_id, project_id)) with check (module13_private.has_project_access(workspace_id, project_id))',
        t || '_update', t
      );
      execute format(
        'create policy %I on public.%I for delete to authenticated using (module13_private.has_project_access(workspace_id, project_id))',
        t || '_delete', t
      );
    end if;
    execute format('revoke all on table public.%I from anon, authenticated, public', t);
    if t = 'label_overrides' then
      execute format('grant select, insert on table public.%I to authenticated', t);
      execute format('grant select, insert on table public.%I to service_role', t);
    else
      execute format('grant select, insert, update, delete on table public.%I to authenticated', t);
      execute format('grant select, insert, update, delete on table public.%I to service_role', t);
    end if;
  end loop;
end $$;
