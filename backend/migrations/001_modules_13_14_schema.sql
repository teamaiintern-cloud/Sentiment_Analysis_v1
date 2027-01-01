-- ============================================================================
-- Modules 13 & 14 Clean Dedicated Schema (Idempotent & Self-Contained)
-- Customer Feedback & Sentiment Intelligence Application
-- Scope: Modules 13.1, 13.2, 13.4, 13.5 and Modules 14.1-14.5
-- No RBAC role restrictions; every authenticated user has full workspace access.
-- Raw CSV/JSON files are stored on local disk (backend/storage/uploads/);
-- only file metadata & extracted/redacted text are stored in PostgreSQL.
-- ============================================================================

begin;

create extension if not exists pgcrypto with schema extensions;

-- ---------------------------------------------------------------------------
-- 1. Core Identity & Workspace Scope (Self-Contained, no external module deps)
-- ---------------------------------------------------------------------------

create table if not exists public.users (
  id uuid primary key,
  email text not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.workspaces (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  owner_id uuid references public.users (id) on delete set null,
  recording_consent_enabled boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.projects (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.users (id) on delete cascade,
  name text not null,
  root_url text,
  workspace_id uuid references public.workspaces (id) on delete restrict,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_projects_workspace_id on public.projects (workspace_id);

-- ---------------------------------------------------------------------------
-- 2. Helper Schema & Functions (Auth-Scoped, NO RBAC Role Restrictions)
-- ---------------------------------------------------------------------------

create schema if not exists module13_private;

revoke all on schema module13_private from public, anon, authenticated;
grant usage on schema module13_private to authenticated, service_role;

create or replace function module13_private.set_updated_at()
returns trigger
language plpgsql
security invoker
set search_path = ''
as $$
begin
  new.updated_at := now();
  return new;
end;
$$;

create or replace function module13_private.jwt_app_metadata()
returns jsonb
language sql
stable
security invoker
set search_path = ''
as $$
  select coalesce((select auth.jwt()) -> 'app_metadata', '{}'::jsonb);
$$;

create or replace function module13_private.jwt_workspace_id()
returns uuid
language sql
stable
security invoker
set search_path = ''
as $$
  select nullif(module13_private.jwt_app_metadata() ->> 'workspace_id', '')::uuid;
$$;

create or replace function module13_private.jwt_project_id()
returns uuid
language sql
stable
security invoker
set search_path = ''
as $$
  select nullif(module13_private.jwt_app_metadata() ->> 'project_id', '')::uuid;
$$;

create or replace function module13_private.has_workspace_access(p_workspace_id uuid)
returns boolean
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_uid uuid := (select auth.uid());
  v_jwt_ws uuid := module13_private.jwt_workspace_id();
begin
  if p_workspace_id is null or v_uid is null then
    return false;
  end if;
  if v_jwt_ws is not null then
    return v_jwt_ws = p_workspace_id;
  end if;
  return exists (
    select 1 from public.workspaces w where w.id = p_workspace_id and w.owner_id = v_uid
  ) or exists (
    select 1 from public.projects p where p.workspace_id = p_workspace_id and p.owner_id = v_uid
  );
end;
$$;

create or replace function module13_private.has_project_access(p_workspace_id uuid, p_project_id uuid)
returns boolean
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_uid uuid := (select auth.uid());
  v_jwt_ws uuid := module13_private.jwt_workspace_id();
  v_jwt_pr uuid := module13_private.jwt_project_id();
begin
  if p_workspace_id is null or p_project_id is null or v_uid is null then
    return false;
  end if;
  if v_jwt_ws is not null then
    if v_jwt_ws <> p_workspace_id then
      return false;
    end if;
    if v_jwt_pr is not null and v_jwt_pr <> p_project_id then
      return false;
    end if;
    return true;
  end if;
  return exists (
    select 1 from public.projects p
    where p.id = p_project_id
      and p.owner_id = v_uid
      and (p.workspace_id is null or p.workspace_id = p_workspace_id)
  );
end;
$$;

-- ---------------------------------------------------------------------------
-- 3. Module 13.1: Ingestion Sources, Canonical Feedback Items, Import Errors
-- ---------------------------------------------------------------------------

create table if not exists public.feedback_sources (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  type text not null,
  auth_ref text,
  status text not null default 'active',
  cursor_state jsonb not null default '{}'::jsonb,
  last_sync_at timestamptz,
  revoked_at timestamptz,
  dataset_type text not null default 'owned',
  display_name text,
  file_name text,
  file_size bigint,
  file_path text,
  row_counts jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.feedback_sources add column if not exists file_name text;
alter table public.feedback_sources add column if not exists file_size bigint;
alter table public.feedback_sources add column if not exists file_path text;
alter table public.feedback_sources add column if not exists row_counts jsonb not null default '{}'::jsonb;

alter table public.feedback_sources drop constraint if exists feedback_sources_type_chk;
alter table public.feedback_sources
  add constraint feedback_sources_type_chk
  check (type in ('text', 'csv', 'json', 'mcp', 'oauth', 'internal'));

alter table public.feedback_sources drop constraint if exists feedback_sources_status_chk;
alter table public.feedback_sources
  add constraint feedback_sources_status_chk
  check (status in ('active', 'paused', 'error', 'revoked'));

alter table public.feedback_sources drop constraint if exists feedback_sources_dataset_type_chk;
alter table public.feedback_sources
  add constraint feedback_sources_dataset_type_chk
  check (dataset_type in ('owned', 'competitor'));

create index if not exists feedback_sources_tenant_idx on public.feedback_sources (workspace_id, project_id);
create index if not exists feedback_sources_project_id_idx on public.feedback_sources (project_id);

create table if not exists public.feedback_items (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  source_id uuid not null references public.feedback_sources (id) on delete cascade,
  external_id text not null,
  dataset_type text not null default 'owned',
  observed_at timestamptz,
  redacted_original text not null,
  lang text,
  status text not null default 'accepted',
  metadata_json jsonb not null default '{}'::jsonb,
  analysis_status text not null default 'pending',
  overall_sentiment text,
  overall_confidence numeric(5,4),
  analysis_tier text,
  search_tsv tsvector generated always as (to_tsvector('simple', coalesce(redacted_original, ''))) stored,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint feedback_items_source_external_uidx unique (project_id, source_id, external_id)
);

alter table public.feedback_items add column if not exists overall_sentiment text;
alter table public.feedback_items add column if not exists overall_confidence numeric(5,4);
alter table public.feedback_items add column if not exists analysis_tier text;

alter table public.feedback_items drop constraint if exists feedback_items_lang_chk;
alter table public.feedback_items drop constraint if exists feedback_items_analysis_status_chk;
alter table public.feedback_items
  add constraint feedback_items_analysis_status_chk
  check (analysis_status in ('COMPLETED', 'FAILED', 'pending', 'queued', 'complete', 'skipped', 'tagged', 'review', 'failed'));

alter table public.feedback_items drop constraint if exists feedback_items_overall_sentiment_chk;
alter table public.feedback_items
  add constraint feedback_items_overall_sentiment_chk
  check (overall_sentiment is null or overall_sentiment in ('positive', 'negative', 'neutral', 'mixed'));

alter table public.feedback_items drop constraint if exists feedback_items_analysis_tier_chk;
alter table public.feedback_items
  add constraint feedback_items_analysis_tier_chk
  check (analysis_tier is null or analysis_tier in ('LOCAL', 'LLM_API', 'HYBRID'));

create index if not exists feedback_items_tenant_idx on public.feedback_items (workspace_id, project_id);
create index if not exists feedback_items_source_id_idx on public.feedback_items (source_id);
create index if not exists feedback_items_dataset_idx on public.feedback_items (workspace_id, project_id, dataset_type);
create index if not exists feedback_items_search_tsv_idx on public.feedback_items using gin (search_tsv);

create table if not exists public.import_errors (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  source_id uuid not null references public.feedback_sources (id) on delete cascade,
  import_batch_id uuid not null,
  row_number integer,
  external_id text,
  error_code text not null,
  error_reason text not null,
  created_at timestamptz not null default now()
);

create index if not exists import_errors_tenant_idx on public.import_errors (workspace_id, project_id);
create index if not exists import_errors_source_id_idx on public.import_errors (source_id);

-- ---------------------------------------------------------------------------
-- 4. Module 13.2: Conditional Translation, Cache & Glossary
-- ---------------------------------------------------------------------------

create table if not exists public.feedback_translations (
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  feedback_id uuid not null references public.feedback_items (id) on delete cascade,
  target_lang text not null,
  source_lang text not null,
  lang_conf numeric(5,4),
  engine_ver text not null,
  translated_text text not null,
  reviewer_corrected boolean not null default false,
  pii_verified boolean not null default false,
  search_tsv tsvector generated always as (to_tsvector('simple', coalesce(translated_text, ''))) stored,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (workspace_id, feedback_id, target_lang)
);

alter table public.feedback_translations drop constraint if exists feedback_translations_source_lang_chk;
alter table public.feedback_translations drop constraint if exists feedback_translations_target_lang_chk;

create table if not exists public.feedback_translation_cache (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  sha256_text text not null,
  source_lang text not null,
  target_lang text not null,
  engine_version text not null,
  translated_text text not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint feedback_translation_cache_key_uidx
    unique (workspace_id, sha256_text, source_lang, target_lang, engine_version)
);

create table if not exists public.translation_glossary_terms (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid references public.projects (id) on delete cascade,
  source_lang text not null,
  target_lang text not null,
  source_term text not null,
  locked_translation text not null,
  locked boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint translation_glossary_terms_uidx
    unique (workspace_id, source_lang, target_lang, source_term)
);

-- ---------------------------------------------------------------------------
-- 5. Module 13.4: PII Rules, Audit, Encrypted Vault & FTS
-- ---------------------------------------------------------------------------

create table if not exists public.pii_rules (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid references public.projects (id) on delete cascade,
  name text not null,
  entity_type text not null,
  pattern text not null,
  enabled boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.pii_rules drop constraint if exists pii_rules_entity_type_chk;
alter table public.pii_rules
  add constraint pii_rules_entity_type_chk
  check (entity_type in (
    'PERSON', 'EMAIL', 'PHONE', 'CARD', 'IBAN', 'ORDER_ID', 'ACCOUNT_ID',
    'CNIC', 'SSN', 'IP', 'ADDRESS', 'LOCATION', 'HANDLE', 'CUSTOM'
  ));

create table if not exists public.redaction_audit (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid references public.projects (id) on delete set null,
  actor_id uuid,
  action text not null,
  feedback_id uuid references public.feedback_items (id) on delete set null,
  token_id uuid,
  entity_types text[] not null default '{}'::text[],
  created_at timestamptz not null default now()
);

alter table public.redaction_audit drop constraint if exists redaction_audit_action_chk;
alter table public.redaction_audit
  add constraint redaction_audit_action_chk
  check (action in ('redact', 'verify', 'vault_store', 'vault_reveal', 'vault_delete', 'subject_delete', 'quarantine'));

create table if not exists public.pii_vault_encrypted (
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  token_id uuid not null default gen_random_uuid(),
  project_id uuid references public.projects (id) on delete cascade,
  feedback_id uuid not null references public.feedback_items (id) on delete cascade,
  placeholder text not null,
  entity_type text not null,
  aes256_ciphertext bytea not null,
  expires_at timestamptz not null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (workspace_id, token_id)
);

alter table public.pii_vault_encrypted add column if not exists placeholder text not null default '[CUSTOM_1]';
alter table public.pii_vault_encrypted add column if not exists updated_at timestamptz not null default now();

alter table public.pii_vault_encrypted drop constraint if exists pii_vault_entity_type_chk;
alter table public.pii_vault_encrypted
  add constraint pii_vault_entity_type_chk
  check (entity_type in (
    'PERSON', 'EMAIL', 'PHONE', 'CARD', 'IBAN', 'ORDER_ID', 'ACCOUNT_ID',
    'CNIC', 'SSN', 'IP', 'ADDRESS', 'LOCATION', 'HANDLE', 'CUSTOM'
  ));

alter table public.pii_vault_encrypted drop constraint if exists pii_vault_placeholder_chk;
alter table public.pii_vault_encrypted
  add constraint pii_vault_placeholder_chk
  check (placeholder ~ '^\[[A-Z_]+_[0-9]+\]$');

create index if not exists pii_vault_encrypted_feedback_id_idx on public.pii_vault_encrypted (feedback_id);

create table if not exists public.feedback_fts_documents (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  source_id uuid references public.feedback_sources (id) on delete cascade,
  feedback_id uuid references public.feedback_items (id) on delete cascade,
  recording_id uuid,
  seg_idx integer,
  dataset_type text not null default 'owned',
  doc_kind text not null,
  redacted_text text not null,
  lang text,
  search_tsv tsvector generated always as (to_tsvector('simple', coalesce(redacted_text, ''))) stored,
  created_at timestamptz not null default now()
);

create index if not exists feedback_fts_documents_search_tsv_idx on public.feedback_fts_documents using gin (search_tsv);

-- ---------------------------------------------------------------------------
-- 6. Module 13.5: Returns, SKUs, Cohorts & Competitor Datasets
-- ---------------------------------------------------------------------------

create table if not exists public.product_catalog_skus (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  sku text not null,
  variant text,
  size text,
  defect_codes text[] not null default '{}'::text[],
  active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create unique index if not exists product_catalog_skus_nat_uidx
  on public.product_catalog_skus (project_id, sku, coalesce(variant, ''), coalesce(size, ''));

create table if not exists public.eligible_order_cohorts (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  sku text,
  variant text,
  size text,
  cohort_label text,
  window_start timestamptz,
  window_end timestamptz,
  eligible_orders integer,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists public.product_returns (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  catalog_sku_id uuid references public.product_catalog_skus (id) on delete set null,
  sku text,
  variant text,
  size text,
  defect_code text,
  order_id text,
  returned_at timestamptz,
  eligible_cohort_id uuid references public.eligible_order_cohorts (id) on delete set null,
  qa_task_id uuid,
  dataset_type text not null default 'owned',
  feedback_id uuid references public.feedback_items (id) on delete set null,
  comment_redacted text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint product_returns_dataset_type_chk check (dataset_type = 'owned')
);

create table if not exists public.competitor_datasets (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  source_id uuid references public.feedback_sources (id) on delete set null,
  name text not null,
  permission_scope text not null default 'all_users',
  license_note text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- ---------------------------------------------------------------------------
-- 7. Module 14.1-14.3: Taxonomy, ABSA, Signals, Overrides, Hybrid Jobs & Trace
-- ---------------------------------------------------------------------------

create table if not exists public.taxonomy_versions (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  version integer not null,
  themes_json jsonb not null,
  synonyms_json jsonb not null default '{}'::jsonb,
  regex_split_rules jsonb not null default '["but","however","although","yet","except","though","whereas","lekin","magar"]'::jsonb,
  exclusions_json jsonb not null default '{}'::jsonb,
  active boolean not null default false,
  effective_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint taxonomy_versions_tenant_version_uidx unique (workspace_id, project_id, version)
);

create unique index if not exists taxonomy_versions_one_active_uidx
  on public.taxonomy_versions (workspace_id, project_id) where active;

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
  tier text not null default 'LOCAL',
  confidence numeric(5,4),
  model_ver text not null,
  needs_review boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.aspect_labels drop constraint if exists aspect_labels_tier_chk;
alter table public.aspect_labels
  add constraint aspect_labels_tier_chk
  check (tier in ('SPACY', 'LOCAL', 'LLM', 'LLM_API'));

alter table public.aspect_labels drop constraint if exists aspect_labels_polarity_chk;
alter table public.aspect_labels
  add constraint aspect_labels_polarity_chk
  check (polarity in ('positive', 'negative', 'neutral', 'mixed', 'uncertain'));

create unique index if not exists aspect_labels_idempotent_uidx
  on public.aspect_labels (workspace_id, feedback_id, taxonomy_ver, theme_id, coalesce(quote_start, -1));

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
  constraint label_overrides_target_chk check (target_table in ('aspect_labels', 'signal_labels'))
);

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
  constraint signal_labels_feedback_uidx unique (workspace_id, feedback_id)
);

alter table public.signal_labels drop constraint if exists signal_labels_intent_chk;
alter table public.signal_labels
  add constraint signal_labels_intent_chk
  check (stated_intent in (
    'refund_request', 'delivery_issue', 'delivery_delay', 'product_defect',
    'bug_report', 'billing_issue', 'feature_request', 'praise',
    'general_inquiry', 'unknown', 'other'
  ));

alter table public.signal_labels drop constraint if exists signal_labels_tone_chk;
alter table public.signal_labels
  add constraint signal_labels_tone_chk
  check (inferred_tone in (
    'frustrated', 'frustration', 'satisfied', 'satisfaction',
    'urgent', 'urgency', 'angry', 'confused', 'confusion',
    'neutral', 'unknown'
  ));

create table if not exists public.routing_rules (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  intent text not null,
  queue text not null,
  active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint routing_rules_tenant_intent_uidx unique (workspace_id, project_id, intent)
);

alter table public.routing_rules drop constraint if exists routing_rules_intent_chk;
alter table public.routing_rules
  add constraint routing_rules_intent_chk
  check (intent in (
    'refund_request', 'delivery_issue', 'delivery_delay', 'product_defect',
    'bug_report', 'billing_issue', 'feature_request', 'praise',
    'general_inquiry', 'unknown', 'other'
  ));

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
  constraint routing_suggestions_feedback_uidx unique (workspace_id, feedback_id)
);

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
  path_json jsonb not null default '{}'::jsonb,
  pipeline_trace jsonb not null default '{}'::jsonb,
  error_reason text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint classification_jobs_job_key_uidx unique (workspace_id, job_key)
);

alter table public.classification_jobs add column if not exists path_json jsonb not null default '{}'::jsonb;
alter table public.classification_jobs add column if not exists pipeline_trace jsonb not null default '{}'::jsonb;

alter table public.classification_jobs drop constraint if exists classification_jobs_status_chk;
alter table public.classification_jobs
  add constraint classification_jobs_status_chk
  check (status in (
    'COMPLETED', 'FAILED', 'PENDING', 'TAGGED_LOCAL', 'TAGGED_LLM', 'REVIEW_REQUIRED', 'HUMAN_REVIEWED'
  ));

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
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.model_routing_telemetry add column if not exists updated_at timestamptz not null default now();

-- ---------------------------------------------------------------------------
-- 8. Module 14.4-14.5: Themes, Observations, Highlights & Curation
-- ---------------------------------------------------------------------------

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
  dataset_type text not null default 'owned',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

alter table public.observations add column if not exists dataset_type text not null default 'owned';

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

create table if not exists public.observation_aliases (
  workspace_id uuid not null references public.workspaces (id) on delete cascade,
  project_id uuid not null references public.projects (id) on delete cascade,
  old_obs_id uuid primary key,
  new_obs_id uuid not null references public.observations (obs_id) on delete cascade,
  created_at timestamptz not null default now()
);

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

-- ---------------------------------------------------------------------------
-- 9. Open Workspace RLS Policies (Every Authenticated User in Workspace)
--    Zero RBAC role restrictions on vault, competitors, curation, or audit.
-- ---------------------------------------------------------------------------

do $$
declare
  t text;
begin
  foreach t in array array[
    'feedback_sources','feedback_items','import_errors','feedback_translations',
    'feedback_fts_documents','product_catalog_skus','eligible_order_cohorts',
    'product_returns','competitor_datasets','taxonomy_versions','aspect_labels',
    'signal_labels','routing_rules','routing_suggestions','tenant_threshold_configs',
    'classification_jobs','model_routing_telemetry','themes','observations',
    'observation_members','highlights','observation_aliases','observation_revisions'
  ]
  loop
    execute format('alter table public.%I enable row level security', t);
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
    execute format('grant select, insert, update, delete on table public.%I to authenticated, service_role', t);
  end loop;
end $$;

-- Workspace-scoped tables (including PII vault & audit — full access for logged-in workspace users)
do $$
declare
  t text;
begin
  foreach t in array array[
    'pii_rules','pii_vault_encrypted','redaction_audit',
    'feedback_translation_cache','translation_glossary_terms'
  ]
  loop
    execute format('alter table public.%I enable row level security', t);
    execute format('drop policy if exists %I on public.%I', t || '_select', t);
    execute format('drop policy if exists %I on public.%I', t || '_insert', t);
    execute format('drop policy if exists %I on public.%I', t || '_update', t);
    execute format('drop policy if exists %I on public.%I', t || '_delete', t);
    execute format(
      'create policy %I on public.%I for select to authenticated using (module13_private.has_workspace_access(workspace_id))',
      t || '_select', t
    );
    execute format(
      'create policy %I on public.%I for insert to authenticated with check (module13_private.has_workspace_access(workspace_id))',
      t || '_insert', t
    );
    execute format(
      'create policy %I on public.%I for update to authenticated using (module13_private.has_workspace_access(workspace_id)) with check (module13_private.has_workspace_access(workspace_id))',
      t || '_update', t
    );
    execute format(
      'create policy %I on public.%I for delete to authenticated using (module13_private.has_workspace_access(workspace_id))',
      t || '_delete', t
    );
    execute format('grant select, insert, update, delete on table public.%I to authenticated, service_role', t);
  end loop;
end $$;

commit;
