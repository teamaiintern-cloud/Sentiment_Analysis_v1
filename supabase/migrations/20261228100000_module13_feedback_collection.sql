-- Module 13: Feedback Collection & Analysis
-- Governed ingestion, privacy, multilingual, voice, returns, competitor isolation.
-- Reversible companion: 20261228100000_module13_feedback_collection.down.sql
-- Never store raw PII, OAuth tokens, or audio bytes in these tables.

begin;

create extension if not exists pgcrypto with schema extensions;

-- ---------------------------------------------------------------------------
-- Platform stubs required because parent tenant objects were missing.
-- These are NOT Module 18 RBAC. Flagged as platform dependencies.
-- ---------------------------------------------------------------------------

create table if not exists public.workspaces (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  owner_id uuid references public.users (id) on delete set null,
  recording_consent_enabled boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

comment on table public.workspaces is
  'PLATFORM STUB for Module 13 FKs. The live project had no workspaces table. Module 18 owns the real tenant/RBAC model.';

alter table public.projects
  add column if not exists workspace_id uuid references public.workspaces (id) on delete restrict;

comment on column public.projects.workspace_id is
  'PLATFORM STUB column so Module 13 rows can bind project_id to a workspace. Existing crawler projects table had no workspace_id.';

create index if not exists idx_projects_workspace_id
  on public.projects (workspace_id);

-- ---------------------------------------------------------------------------
-- Private helper schema for RLS predicates. Not a Data API schema.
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

create or replace function module13_private.jwt_roles()
returns text[]
language sql
stable
security invoker
set search_path = ''
as $$
  select coalesce(
    array(
      select jsonb_array_elements_text(module13_private.jwt_app_metadata() -> 'roles')
    ),
    case
      when nullif(module13_private.jwt_app_metadata() ->> 'role', '') is null then '{}'::text[]
      else array[module13_private.jwt_app_metadata() ->> 'role']
    end
  );
$$;

create or replace function module13_private.is_privileged_compliance()
returns boolean
language sql
stable
security invoker
set search_path = ''
as $$
  select module13_private.jwt_roles() && array['compliance', 'support', 'admin']::text[];
$$;

create or replace function module13_private.has_competitor_access()
returns boolean
language sql
stable
security invoker
set search_path = ''
as $$
  select
    coalesce((module13_private.jwt_app_metadata() ->> 'competitor_access')::boolean, false)
    or module13_private.jwt_roles() && array['competitor_analyst', 'admin']::text[];
$$;

-- SECURITY DEFINER is required because public.projects currently has RLS enabled
-- and zero policies, so an invoker lookup would always fail for authenticated.
-- The function still checks auth.uid() and JWT tenant claims before returning true.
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
    select 1
    from public.workspaces w
    where w.id = p_workspace_id
      and w.owner_id = v_uid
  ) or exists (
    select 1
    from public.projects p
    where p.workspace_id = p_workspace_id
      and p.owner_id = v_uid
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
    select 1
    from public.projects p
    where p.id = p_project_id
      and p.owner_id = v_uid
      and (p.workspace_id is null or p.workspace_id = p_workspace_id)
  );
end;
$$;

revoke all on function module13_private.set_updated_at() from public, anon, authenticated;
revoke all on function module13_private.jwt_app_metadata() from public, anon;
revoke all on function module13_private.jwt_workspace_id() from public, anon;
revoke all on function module13_private.jwt_project_id() from public, anon;
revoke all on function module13_private.jwt_roles() from public, anon;
revoke all on function module13_private.is_privileged_compliance() from public, anon;
revoke all on function module13_private.has_competitor_access() from public, anon;
revoke all on function module13_private.has_workspace_access(uuid) from public, anon;
revoke all on function module13_private.has_project_access(uuid, uuid) from public, anon;
grant execute on function module13_private.jwt_app_metadata() to authenticated, service_role;
grant execute on function module13_private.jwt_workspace_id() to authenticated, service_role;
grant execute on function module13_private.jwt_project_id() to authenticated, service_role;
grant execute on function module13_private.jwt_roles() to authenticated, service_role;
grant execute on function module13_private.is_privileged_compliance() to authenticated, service_role;
grant execute on function module13_private.has_competitor_access() to authenticated, service_role;
grant execute on function module13_private.has_workspace_access(uuid) to authenticated, service_role;
grant execute on function module13_private.has_project_access(uuid, uuid) to authenticated, service_role;

-- ---------------------------------------------------------------------------
-- 1) feedback_sources  [13.1 / CH-I01]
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
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint feedback_sources_type_chk
    check (type in ('csv', 'json', 'mcp', 'oauth', 'internal')),
  constraint feedback_sources_status_chk
    check (status in ('active', 'paused', 'error', 'revoked')),
  constraint feedback_sources_dataset_type_chk
    check (dataset_type in ('owned', 'competitor')),
  constraint feedback_sources_auth_ref_not_token_chk
    check (
      auth_ref is null
      or (
        auth_ref !~* '(bearer |sk-|eyJ|oauth_token|access_token|refresh_token)'
        and length(auth_ref) <= 512
      )
    ),
  constraint feedback_sources_revoked_status_chk
    check (
      (revoked_at is null and status <> 'revoked')
      or (revoked_at is not null and status = 'revoked')
    )
);

comment on table public.feedback_sources is
  '13.1 / CH-I01 front door for CSV/JSON, internal streams, MCP, and OAuth sources. auth_ref is a secrets-vault pointer, never a token.';
comment on column public.feedback_sources.cursor_state is
  'Sync cursor. Application must advance this only after the ingest DB transaction commits.';
comment on column public.feedback_sources.dataset_type is
  'Added helper so competitor sources stay isolated from owned customer metrics.';
comment on column public.feedback_sources.display_name is
  'Added helper label. Plan specified type/auth_ref/status/cursor/last_sync/revoked_at only.';

create index if not exists feedback_sources_tenant_idx
  on public.feedback_sources (workspace_id, project_id);
create index if not exists feedback_sources_project_id_idx
  on public.feedback_sources (project_id);
create index if not exists feedback_sources_active_idx
  on public.feedback_sources (workspace_id, project_id)
  where revoked_at is null;

-- ---------------------------------------------------------------------------
-- 2) feedback_items  [13.1, 13.4, 13.5]
-- ---------------------------------------------------------------------------

create table if not exists public.feedback_items (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  source_id uuid not null references public.feedback_sources (id) on delete cascade,
  external_id text not null,
  dataset_type text not null,
  observed_at timestamptz,
  redacted_original text not null,
  lang text,
  status text not null default 'accepted',
  metadata_json jsonb not null default '{}'::jsonb,
  analysis_status text not null default 'pending',
  search_tsv tsvector generated always as (
    to_tsvector('simple', coalesce(redacted_original, ''))
  ) stored,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint feedback_items_source_external_uidx
    unique (project_id, source_id, external_id),
  constraint feedback_items_dataset_type_chk
    check (dataset_type in ('owned', 'competitor')),
  constraint feedback_items_status_chk
    check (status in ('accepted', 'hidden', 'quarantined')),
  constraint feedback_items_analysis_status_chk
    check (analysis_status in ('pending', 'queued', 'complete', 'skipped')),
  constraint feedback_items_redacted_original_chk
    check (length(btrim(redacted_original)) > 0),
  constraint feedback_items_lang_chk
    check (lang is null or lang in ('en', 'ur', 'ur-latn', 'ar', 'es', 'fr', 'unknown'))
);

comment on table public.feedback_items is
  'Canonical redacted feedback. Unique (project_id, source_id, external_id) is the idempotent upsert. Raw PII is forbidden.';
comment on column public.feedback_items.source_id is
  'Added because UNIQUE(project_id, source_id, external_id) requires it.';
comment on column public.feedback_items.external_id is
  'Added because UNIQUE(project_id, source_id, external_id) requires it.';
comment on column public.feedback_items.analysis_status is
  'Module 14 enqueue hook only. Module 14 job tables are not created here.';
comment on column public.feedback_items.metadata_json is
  'Canonical importer metadata: timestamp, channel, product/SKU, region, app version, agent/customer tier.';
comment on column public.feedback_items.search_tsv is
  'FTS over redacted_original only. Hidden/revoked rows are excluded by RLS and by deleting FTS documents.';

create index if not exists feedback_items_tenant_idx
  on public.feedback_items (workspace_id, project_id);
create index if not exists feedback_items_source_id_idx
  on public.feedback_items (source_id);
create index if not exists feedback_items_dataset_idx
  on public.feedback_items (workspace_id, project_id, dataset_type);
create index if not exists feedback_items_analysis_pending_idx
  on public.feedback_items (workspace_id, project_id, analysis_status)
  where analysis_status in ('pending', 'queued');
create index if not exists feedback_items_search_tsv_idx
  on public.feedback_items using gin (search_tsv);
create index if not exists feedback_items_metadata_gin_idx
  on public.feedback_items using gin (metadata_json);

-- ---------------------------------------------------------------------------
-- 3) import_errors  [13.1]
-- ---------------------------------------------------------------------------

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
  created_at timestamptz not null default now(),
  constraint import_errors_row_or_external_chk
    check (row_number is not null or external_id is not null),
  constraint import_errors_error_code_chk
    check (error_code in ('empty', 'malformed', 'spam', 'irrelevant', 'schema', 'pii_uncertain')),
  constraint import_errors_reason_chk
    check (length(btrim(error_reason)) > 0)
);

comment on table public.import_errors is
  '13.1 row-level reject log. Plan named the table but not columns. error_reason must be raw-safe and contain no PII.';

create index if not exists import_errors_tenant_idx
  on public.import_errors (workspace_id, project_id);
create index if not exists import_errors_source_id_idx
  on public.import_errors (source_id);
create index if not exists import_errors_batch_idx
  on public.import_errors (import_batch_id);

-- ---------------------------------------------------------------------------
-- 4) feedback_translations  [13.2 / CH-M01]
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
  search_tsv tsvector generated always as (
    to_tsvector('simple', coalesce(translated_text, ''))
  ) stored,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (workspace_id, feedback_id, target_lang),
  constraint feedback_translations_target_lang_chk
    check (target_lang in ('en', 'ur', 'ur-latn', 'ar', 'es', 'fr')),
  constraint feedback_translations_source_lang_chk
    check (source_lang in ('en', 'ur', 'ur-latn', 'ar', 'es', 'fr', 'unknown')),
  constraint feedback_translations_lang_conf_chk
    check (lang_conf is null or (lang_conf >= 0 and lang_conf <= 1)),
  constraint feedback_translations_text_chk
    check (length(btrim(translated_text)) > 0)
);

comment on table public.feedback_translations is
  '13.2 / CH-M01 shared-language translation stored beside preserved redacted original. Reviewer correction must not overwrite feedback_items.redacted_original.';
comment on column public.feedback_translations.project_id is
  'Added tenant helper. Plan keys were workspace_id, feedback_id, target_lang.';
comment on column public.feedback_translations.pii_verified is
  'Added because 13.2 requires a second PII verification pass on translated text.';

create index if not exists feedback_translations_tenant_idx
  on public.feedback_translations (workspace_id, project_id);
create index if not exists feedback_translations_feedback_id_idx
  on public.feedback_translations (feedback_id);
create index if not exists feedback_translations_search_tsv_idx
  on public.feedback_translations using gin (search_tsv);

-- ---------------------------------------------------------------------------
-- 5) translation cache  [13.2]
-- Plan specified the key, not the table name.
-- ---------------------------------------------------------------------------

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
    unique (workspace_id, sha256_text, source_lang, target_lang, engine_version),
  constraint feedback_translation_cache_sha_chk
    check (sha256_text ~ '^[0-9a-f]{64}$'),
  constraint feedback_translation_cache_text_chk
    check (length(btrim(translated_text)) > 0)
);

comment on table public.feedback_translation_cache is
  '13.2 translation cache. Plan required key (sha256_text, source_lang, target_lang, engine_version) but did not name the table. Tenant-scoped with workspace_id. Caches redacted translated text only.';

create index if not exists feedback_translation_cache_tenant_idx
  on public.feedback_translation_cache (workspace_id);

-- ---------------------------------------------------------------------------
-- 6) tenant glossary  [13.2]
-- Plan specified the lookup, not the table name or columns.
-- ---------------------------------------------------------------------------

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
    unique (workspace_id, source_lang, target_lang, source_term),
  constraint translation_glossary_source_term_chk
    check (length(btrim(source_term)) > 0),
  constraint translation_glossary_locked_translation_chk
    check (length(btrim(locked_translation)) > 0)
);

comment on table public.translation_glossary_terms is
  '13.2 tenant/brand glossary lookup. Plan specified the lookup but not table name or columns. Module 16 memory_items is not created.';

create index if not exists translation_glossary_terms_tenant_idx
  on public.translation_glossary_terms (workspace_id, project_id);

-- ---------------------------------------------------------------------------
-- 7) voice_recordings  [13.3 / CH-M02]
-- ---------------------------------------------------------------------------

create table if not exists public.voice_recordings (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  source_id uuid references public.feedback_sources (id) on delete set null,
  consent_granted boolean not null,
  permission_granted boolean not null,
  consent_evidence_ref text,
  object_key text,
  mime_type text,
  byte_size bigint,
  duration_ms integer,
  ingestion_mode text not null,
  status text not null default 'pending',
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint voice_recordings_ingestion_mode_chk
    check (ingestion_mode in ('live_stt', 'imported_transcript')),
  constraint voice_recordings_status_chk
    check (status in ('pending', 'accepted', 'rejected', 'failed', 'expired')),
  constraint voice_recordings_accept_requires_consent_chk
    check (
      status <> 'accepted'
      or (consent_granted = true and permission_granted = true)
    ),
  constraint voice_recordings_live_audio_chk
    check (
      ingestion_mode <> 'live_stt'
      or status <> 'accepted'
      or (
        object_key is not null
        and mime_type is not null
        and byte_size is not null
        and duration_ms is not null
        and byte_size > 0
        and duration_ms > 0
      )
    ),
  constraint voice_recordings_mime_chk
    check (
      mime_type is null
      or mime_type in ('audio/wav', 'audio/x-wav', 'audio/mpeg', 'audio/mp4', 'audio/ogg', 'audio/webm', 'text/plain')
    )
);

comment on table public.voice_recordings is
  '13.3 / CH-M02 recording metadata only. Raw audio lives in private short-TTL object storage. Plan named DigitalOcean Spaces; this project maps object_key to Supabase Storage bucket voice-recordings.';
comment on column public.voice_recordings.ingestion_mode is
  'imported_transcript labels pre-existing call-center transcripts so they are not treated as live STT.';

create index if not exists voice_recordings_tenant_idx
  on public.voice_recordings (workspace_id, project_id);
create index if not exists voice_recordings_source_id_idx
  on public.voice_recordings (source_id);

-- ---------------------------------------------------------------------------
-- 8) voice_transcripts  [13.3; later reused by 15.2]
-- ---------------------------------------------------------------------------

create table if not exists public.voice_transcripts (
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  recording_id uuid not null references public.voice_recordings (id) on delete cascade,
  seg_idx integer not null,
  spaces_key text,
  engine text not null,
  start_ms integer,
  end_ms integer,
  redacted_text text,
  quality numeric(5,4),
  confidence numeric(5,4),
  status text not null default 'pending',
  search_tsv tsvector generated always as (
    to_tsvector('simple', coalesce(redacted_text, ''))
  ) stored,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (workspace_id, recording_id, seg_idx),
  constraint voice_transcripts_engine_chk
    check (engine in ('vosk', 'gpt', 'imported')),
  constraint voice_transcripts_status_chk
    check (status in ('pending', 'complete', 'FAILED', 'reviewed')),
  constraint voice_transcripts_failed_not_neutral_chk
    check (
      status <> 'FAILED'
      or redacted_text is null
      or length(btrim(redacted_text)) >= 0
    ),
  constraint voice_transcripts_quality_chk
    check (quality is null or (quality >= 0 and quality <= 1)),
  constraint voice_transcripts_confidence_chk
    check (confidence is null or (confidence >= 0 and confidence <= 1)),
  constraint voice_transcripts_window_chk
    check (
      start_ms is null
      or end_ms is null
      or end_ms >= start_ms
    )
);

comment on table public.voice_transcripts is
  '13.3 redacted transcript segments. Module 15.2 will later reuse this pipeline. Module 15 survey tables are not created.';
comment on column public.voice_transcripts.spaces_key is
  'Plan column name retained. Maps to the private Supabase Storage object key because this project uses Supabase Storage, not DigitalOcean Spaces.';
comment on column public.voice_transcripts.confidence is
  'Added because 13.3 narrative requires per-chunk confidence. Registry listed quality.';
comment on column public.voice_transcripts.engine is
  'Plan listed vosk/gpt. imported added so pre-existing transcripts are not labeled as live STT engines.';

create index if not exists voice_transcripts_tenant_idx
  on public.voice_transcripts (workspace_id, project_id);
create index if not exists voice_transcripts_recording_id_idx
  on public.voice_transcripts (recording_id);
create index if not exists voice_transcripts_failed_idx
  on public.voice_transcripts (workspace_id, recording_id)
  where status = 'FAILED';
create index if not exists voice_transcripts_search_tsv_idx
  on public.voice_transcripts using gin (search_tsv);

-- ---------------------------------------------------------------------------
-- 9) pii_rules  [13.4 / CH-I02]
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
  updated_at timestamptz not null default now(),
  constraint pii_rules_entity_type_chk
    check (entity_type in ('PERSON', 'EMAIL', 'PHONE', 'CARD', 'IBAN', 'ORDER_ID', 'ACCOUNT_ID', 'CUSTOM')),
  constraint pii_rules_pattern_chk
    check (length(btrim(pattern)) > 0)
);

comment on table public.pii_rules is
  '13.4 / CH-I02 tenant custom PII patterns and order/account regexes. Patterns only; never seed raw customer PII.';

create index if not exists pii_rules_tenant_idx
  on public.pii_rules (workspace_id, project_id);

-- ---------------------------------------------------------------------------
-- 10) redaction_audit  [13.4]
-- ---------------------------------------------------------------------------

create table if not exists public.redaction_audit (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid references public.projects (id) on delete set null,
  actor_id uuid,
  action text not null,
  feedback_id uuid references public.feedback_items (id) on delete set null,
  token_id uuid,
  entity_types text[] not null default '{}'::text[],
  created_at timestamptz not null default now(),
  constraint redaction_audit_action_chk
    check (action in ('redact', 'verify', 'vault_store', 'vault_reveal', 'subject_delete', 'quarantine'))
);

comment on table public.redaction_audit is
  '13.4 audit metadata only. Vault reveal is audited. Never store raw PII or ciphertext here.';

create index if not exists redaction_audit_tenant_idx
  on public.redaction_audit (workspace_id, project_id);
create index if not exists redaction_audit_feedback_id_idx
  on public.redaction_audit (feedback_id);
create index if not exists redaction_audit_token_id_idx
  on public.redaction_audit (token_id);

-- ---------------------------------------------------------------------------
-- 11) pii_vault_encrypted  [optional 13.4 / CH-I02]
-- ---------------------------------------------------------------------------

create table if not exists public.pii_vault_encrypted (
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  token_id uuid not null default gen_random_uuid(),
  project_id uuid references public.projects (id) on delete cascade,
  feedback_id uuid not null references public.feedback_items (id) on delete cascade,
  entity_type text not null,
  aes256_ciphertext bytea not null,
  expires_at timestamptz not null,
  created_at timestamptz not null default now(),
  primary key (workspace_id, token_id),
  constraint pii_vault_entity_type_chk
    check (entity_type in ('PERSON', 'EMAIL', 'PHONE', 'CARD', 'IBAN', 'ORDER_ID', 'ACCOUNT_ID', 'CUSTOM')),
  constraint pii_vault_ciphertext_chk
    check (octet_length(aes256_ciphertext) > 0)
);

comment on table public.pii_vault_encrypted is
  'Optional segregated AES-256 TTL vault. Compliance/support ACL only. Never queried by search, analytics, or AI. Analytics placeholders look like [PERSON_1].';
comment on column public.pii_vault_encrypted.project_id is
  'Added tenant helper for project-scoped vault purge. Plan keys were workspace_id, token_id.';

create index if not exists pii_vault_encrypted_feedback_id_idx
  on public.pii_vault_encrypted (feedback_id);
create index if not exists pii_vault_encrypted_expires_idx
  on public.pii_vault_encrypted (expires_at);

-- ---------------------------------------------------------------------------
-- 12) product_catalog_skus  [13.5 / CH-I08]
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
  updated_at timestamptz not null default now(),
  constraint product_catalog_skus_sku_chk
    check (length(btrim(sku)) > 0)
);

comment on table public.product_catalog_skus is
  '13.5 / CH-I08 SKU validation lookup. Plan named the table; columns filled for SKU, variant, size, and defect/damage code support.';

create unique index if not exists product_catalog_skus_nat_uidx
  on public.product_catalog_skus (
    project_id,
    sku,
    coalesce(variant, ''),
    coalesce(size, '')
  );
create index if not exists product_catalog_skus_tenant_idx
  on public.product_catalog_skus (workspace_id, project_id);
create index if not exists product_catalog_skus_sku_idx
  on public.product_catalog_skus (project_id, sku);

-- ---------------------------------------------------------------------------
-- Eligible order cohorts: plan required eligible_orders / eligible_cohort_id
-- but did not name the denominator table.
-- ---------------------------------------------------------------------------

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
  updated_at timestamptz not null default now(),
  constraint eligible_order_cohorts_orders_chk
    check (eligible_orders is null or eligible_orders >= 0),
  constraint eligible_order_cohorts_window_chk
    check (
      window_start is null
      or window_end is null
      or window_end >= window_start
    )
);

comment on table public.eligible_order_cohorts is
  'Minimal denominator table for 13.5 return-rate math: 100 * returned_orders / eligible_orders. Plan required eligible_cohort_id / eligible_orders but did not name this table. eligible_orders stays NULL when missing, never forced to 0.';

create index if not exists eligible_order_cohorts_tenant_idx
  on public.eligible_order_cohorts (workspace_id, project_id);

-- ---------------------------------------------------------------------------
-- 13) product_returns  [13.5]
-- ---------------------------------------------------------------------------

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
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint product_returns_dataset_type_chk
    check (dataset_type = 'owned')
);

comment on table public.product_returns is
  '13.5 own-product returns linked to SKU/variant/size/defect. Competitor private sales/return rates are forbidden. qa_task_id is a nullable Module 16 hook only.';
comment on column public.product_returns.catalog_sku_id is
  'Added FK helper to product_catalog_skus. Plan implied SKU validation.';
comment on column public.product_returns.qa_task_id is
  'Nullable reference only. Module 16 Action Center tables are not created.';
comment on column public.product_returns.dataset_type is
  'Added hard discriminator so returns cannot be stored as competitor metrics.';

create index if not exists product_returns_tenant_idx
  on public.product_returns (workspace_id, project_id);
create index if not exists product_returns_sku_idx
  on public.product_returns (project_id, sku);
create index if not exists product_returns_cohort_idx
  on public.product_returns (eligible_cohort_id);
create index if not exists product_returns_catalog_sku_id_idx
  on public.product_returns (catalog_sku_id);

-- ---------------------------------------------------------------------------
-- 14) competitor_datasets  [13.5]
-- ---------------------------------------------------------------------------

create table if not exists public.competitor_datasets (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  source_id uuid references public.feedback_sources (id) on delete set null,
  name text not null,
  permission_scope text not null default 'competitor_analyst',
  license_note text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint competitor_datasets_name_chk
    check (length(btrim(name)) > 0)
);

comment on table public.competitor_datasets is
  '13.5 isolated permitted public competitor reviews. Separate workspace permissions. Does not store private rival sales or return rates.';

create index if not exists competitor_datasets_tenant_idx
  on public.competitor_datasets (workspace_id, project_id);
create index if not exists competitor_datasets_source_id_idx
  on public.competitor_datasets (source_id);

-- ---------------------------------------------------------------------------
-- FTS documents. Plan required tenant-scoped tsvector FTS and revoke-hide,
-- but did not name a documents table.
-- ---------------------------------------------------------------------------

create table if not exists public.feedback_fts_documents (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references public.workspaces (id) on delete restrict,
  project_id uuid not null references public.projects (id) on delete cascade,
  source_id uuid references public.feedback_sources (id) on delete cascade,
  feedback_id uuid references public.feedback_items (id) on delete cascade,
  recording_id uuid references public.voice_recordings (id) on delete cascade,
  seg_idx integer,
  dataset_type text not null default 'owned',
  doc_kind text not null,
  redacted_text text not null,
  lang text,
  search_tsv tsvector generated always as (
    to_tsvector('simple', coalesce(redacted_text, ''))
  ) stored,
  created_at timestamptz not null default now(),
  constraint feedback_fts_documents_dataset_type_chk
    check (dataset_type in ('owned', 'competitor')),
  constraint feedback_fts_documents_kind_chk
    check (doc_kind in ('feedback', 'translation', 'transcript')),
  constraint feedback_fts_documents_text_chk
    check (length(btrim(redacted_text)) > 0)
);

comment on table public.feedback_fts_documents is
  'Tenant-scoped FTS documents over redacted text only. Deleted immediately when a source is revoked so restricted text leaves search.';

create index if not exists feedback_fts_documents_tenant_idx
  on public.feedback_fts_documents (workspace_id, project_id);
create index if not exists feedback_fts_documents_source_id_idx
  on public.feedback_fts_documents (source_id);
create index if not exists feedback_fts_documents_feedback_id_idx
  on public.feedback_fts_documents (feedback_id);
create index if not exists feedback_fts_documents_recording_idx
  on public.feedback_fts_documents (recording_id, seg_idx);
create index if not exists feedback_fts_documents_search_tsv_idx
  on public.feedback_fts_documents using gin (search_tsv);
create unique index if not exists feedback_fts_documents_feedback_uidx
  on public.feedback_fts_documents (feedback_id, doc_kind, coalesce(lang, ''))
  where feedback_id is not null and doc_kind in ('feedback', 'translation');
create unique index if not exists feedback_fts_documents_transcript_uidx
  on public.feedback_fts_documents (recording_id, seg_idx)
  where recording_id is not null and doc_kind = 'transcript';

-- Recreate source_is_searchable now that feedback_sources exists.
create or replace function module13_private.source_is_searchable(p_source_id uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1
    from public.feedback_sources s
    where s.id = p_source_id
      and s.revoked_at is null
      and s.status <> 'revoked'
  );
$$;

revoke all on function module13_private.source_is_searchable(uuid) from public, anon;
grant execute on function module13_private.source_is_searchable(uuid) to authenticated, service_role;

-- ---------------------------------------------------------------------------
-- Triggers: updated_at, FTS sync, source revoke cascade
-- ---------------------------------------------------------------------------

create or replace function module13_private.sync_feedback_item_fts()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_source public.feedback_sources%rowtype;
begin
  if tg_op = 'DELETE' then
    delete from public.feedback_fts_documents
    where feedback_id = old.id
      and doc_kind = 'feedback';
    return old;
  end if;

  select * into v_source
  from public.feedback_sources
  where id = new.source_id;

  if v_source.revoked_at is not null or new.status = 'hidden' then
    delete from public.feedback_fts_documents
    where feedback_id = new.id
      and doc_kind = 'feedback';
    return new;
  end if;

  insert into public.feedback_fts_documents (
    workspace_id, project_id, source_id, feedback_id, dataset_type, doc_kind, redacted_text, lang
  ) values (
    new.workspace_id, new.project_id, new.source_id, new.id, new.dataset_type, 'feedback', new.redacted_original, new.lang
  )
  on conflict (feedback_id, doc_kind, coalesce(lang, '')) where feedback_id is not null and doc_kind in ('feedback', 'translation')
  do update set
    redacted_text = excluded.redacted_text,
    lang = excluded.lang,
    dataset_type = excluded.dataset_type,
    source_id = excluded.source_id,
    workspace_id = excluded.workspace_id,
    project_id = excluded.project_id;

  return new;
end;
$$;

create or replace function module13_private.sync_translation_fts()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_item public.feedback_items%rowtype;
  v_source public.feedback_sources%rowtype;
begin
  if tg_op = 'DELETE' then
    delete from public.feedback_fts_documents
    where feedback_id = old.feedback_id
      and doc_kind = 'translation';
    return old;
  end if;

  select * into v_item from public.feedback_items where id = new.feedback_id;
  select * into v_source from public.feedback_sources where id = v_item.source_id;

  if v_item.id is null or v_source.revoked_at is not null or v_item.status = 'hidden' then
    delete from public.feedback_fts_documents
    where feedback_id = new.feedback_id
      and doc_kind = 'translation';
    return new;
  end if;

  insert into public.feedback_fts_documents (
    workspace_id, project_id, source_id, feedback_id, dataset_type, doc_kind, redacted_text, lang
  ) values (
    new.workspace_id, new.project_id, v_item.source_id, new.feedback_id, v_item.dataset_type, 'translation', new.translated_text, new.target_lang
  )
  on conflict (feedback_id, doc_kind, coalesce(lang, '')) where feedback_id is not null and doc_kind in ('feedback', 'translation')
  do update set
    redacted_text = excluded.redacted_text,
    lang = excluded.lang,
    dataset_type = excluded.dataset_type,
    source_id = excluded.source_id;

  return new;
end;
$$;

create or replace function module13_private.sync_transcript_fts()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_rec public.voice_recordings%rowtype;
begin
  if tg_op = 'DELETE' then
    delete from public.feedback_fts_documents
    where recording_id = old.recording_id
      and seg_idx = old.seg_idx
      and doc_kind = 'transcript';
    return old;
  end if;

  select * into v_rec from public.voice_recordings where id = new.recording_id;

  if new.status = 'FAILED' or new.redacted_text is null or length(btrim(new.redacted_text)) = 0 then
    delete from public.feedback_fts_documents
    where recording_id = new.recording_id
      and seg_idx = new.seg_idx
      and doc_kind = 'transcript';
    return new;
  end if;

  if v_rec.source_id is not null and not module13_private.source_is_searchable(v_rec.source_id) then
    delete from public.feedback_fts_documents
    where recording_id = new.recording_id
      and doc_kind = 'transcript';
    return new;
  end if;

  insert into public.feedback_fts_documents (
    workspace_id, project_id, source_id, recording_id, seg_idx, dataset_type, doc_kind, redacted_text
  ) values (
    new.workspace_id, new.project_id, v_rec.source_id, new.recording_id, new.seg_idx, 'owned', 'transcript', new.redacted_text
  )
  on conflict (recording_id, seg_idx) where recording_id is not null and doc_kind = 'transcript'
  do update set
    redacted_text = excluded.redacted_text,
    source_id = excluded.source_id;

  return new;
end;
$$;

create or replace function module13_private.handle_source_revoke_or_delete()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  if tg_op = 'DELETE' then
    delete from public.feedback_fts_documents where source_id = old.id;
    return old;
  end if;

  if new.revoked_at is not null and (old.revoked_at is null or new.status = 'revoked') then
    update public.feedback_items
      set status = 'hidden',
          analysis_status = 'skipped',
          updated_at = now()
      where source_id = new.id
        and status <> 'hidden';

    delete from public.feedback_fts_documents
    where source_id = new.id;
  end if;

  return new;
end;
$$;

create or replace function module13_private.purge_expired_vault_rows()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_count integer;
begin
  delete from public.pii_vault_encrypted
  where expires_at <= now();
  get diagnostics v_count = row_count;
  return v_count;
end;
$$;

-- Unique indexes used as ON CONFLICT targets must match exactly.
-- The partial unique indexes above are the conflict targets.

drop trigger if exists workspaces_set_updated_at on public.workspaces;
create trigger workspaces_set_updated_at
before update on public.workspaces
for each row execute function module13_private.set_updated_at();

drop trigger if exists feedback_sources_set_updated_at on public.feedback_sources;
create trigger feedback_sources_set_updated_at
before update on public.feedback_sources
for each row execute function module13_private.set_updated_at();

drop trigger if exists feedback_items_set_updated_at on public.feedback_items;
create trigger feedback_items_set_updated_at
before update on public.feedback_items
for each row execute function module13_private.set_updated_at();

drop trigger if exists feedback_translations_set_updated_at on public.feedback_translations;
create trigger feedback_translations_set_updated_at
before update on public.feedback_translations
for each row execute function module13_private.set_updated_at();

drop trigger if exists feedback_translation_cache_set_updated_at on public.feedback_translation_cache;
create trigger feedback_translation_cache_set_updated_at
before update on public.feedback_translation_cache
for each row execute function module13_private.set_updated_at();

drop trigger if exists translation_glossary_terms_set_updated_at on public.translation_glossary_terms;
create trigger translation_glossary_terms_set_updated_at
before update on public.translation_glossary_terms
for each row execute function module13_private.set_updated_at();

drop trigger if exists voice_recordings_set_updated_at on public.voice_recordings;
create trigger voice_recordings_set_updated_at
before update on public.voice_recordings
for each row execute function module13_private.set_updated_at();

drop trigger if exists voice_transcripts_set_updated_at on public.voice_transcripts;
create trigger voice_transcripts_set_updated_at
before update on public.voice_transcripts
for each row execute function module13_private.set_updated_at();

drop trigger if exists pii_rules_set_updated_at on public.pii_rules;
create trigger pii_rules_set_updated_at
before update on public.pii_rules
for each row execute function module13_private.set_updated_at();

drop trigger if exists product_catalog_skus_set_updated_at on public.product_catalog_skus;
create trigger product_catalog_skus_set_updated_at
before update on public.product_catalog_skus
for each row execute function module13_private.set_updated_at();

drop trigger if exists eligible_order_cohorts_set_updated_at on public.eligible_order_cohorts;
create trigger eligible_order_cohorts_set_updated_at
before update on public.eligible_order_cohorts
for each row execute function module13_private.set_updated_at();

drop trigger if exists product_returns_set_updated_at on public.product_returns;
create trigger product_returns_set_updated_at
before update on public.product_returns
for each row execute function module13_private.set_updated_at();

drop trigger if exists competitor_datasets_set_updated_at on public.competitor_datasets;
create trigger competitor_datasets_set_updated_at
before update on public.competitor_datasets
for each row execute function module13_private.set_updated_at();

drop trigger if exists feedback_items_fts_aiud on public.feedback_items;
create trigger feedback_items_fts_aiud
after insert or update or delete on public.feedback_items
for each row execute function module13_private.sync_feedback_item_fts();

drop trigger if exists feedback_translations_fts_aiud on public.feedback_translations;
create trigger feedback_translations_fts_aiud
after insert or update or delete on public.feedback_translations
for each row execute function module13_private.sync_translation_fts();

drop trigger if exists voice_transcripts_fts_aiud on public.voice_transcripts;
create trigger voice_transcripts_fts_aiud
after insert or update or delete on public.voice_transcripts
for each row execute function module13_private.sync_transcript_fts();

drop trigger if exists feedback_sources_revoke_aud on public.feedback_sources;
create trigger feedback_sources_revoke_aud
after update or delete on public.feedback_sources
for each row execute function module13_private.handle_source_revoke_or_delete();

-- ---------------------------------------------------------------------------
-- RLS + grants
-- ---------------------------------------------------------------------------

alter table public.workspaces enable row level security;
alter table public.feedback_sources enable row level security;
alter table public.feedback_items enable row level security;
alter table public.import_errors enable row level security;
alter table public.feedback_translations enable row level security;
alter table public.feedback_translation_cache enable row level security;
alter table public.translation_glossary_terms enable row level security;
alter table public.voice_recordings enable row level security;
alter table public.voice_transcripts enable row level security;
alter table public.pii_rules enable row level security;
alter table public.redaction_audit enable row level security;
alter table public.pii_vault_encrypted enable row level security;
alter table public.product_catalog_skus enable row level security;
alter table public.eligible_order_cohorts enable row level security;
alter table public.product_returns enable row level security;
alter table public.competitor_datasets enable row level security;
alter table public.feedback_fts_documents enable row level security;

alter table public.workspaces force row level security;
alter table public.feedback_sources force row level security;
alter table public.feedback_items force row level security;
alter table public.import_errors force row level security;
alter table public.feedback_translations force row level security;
alter table public.feedback_translation_cache force row level security;
alter table public.translation_glossary_terms force row level security;
alter table public.voice_recordings force row level security;
alter table public.voice_transcripts force row level security;
alter table public.pii_rules force row level security;
alter table public.redaction_audit force row level security;
alter table public.pii_vault_encrypted force row level security;
alter table public.product_catalog_skus force row level security;
alter table public.eligible_order_cohorts force row level security;
alter table public.product_returns force row level security;
alter table public.competitor_datasets force row level security;
alter table public.feedback_fts_documents force row level security;

-- Drop existing policies if re-applied
do $$
declare
  r record;
begin
  for r in
    select schemaname, tablename, policyname
    from pg_policies
    where schemaname = 'public'
      and tablename in (
        'workspaces','feedback_sources','feedback_items','import_errors',
        'feedback_translations','feedback_translation_cache','translation_glossary_terms',
        'voice_recordings','voice_transcripts','pii_rules','redaction_audit',
        'pii_vault_encrypted','product_catalog_skus','eligible_order_cohorts',
        'product_returns','competitor_datasets','feedback_fts_documents'
      )
  loop
    execute format('drop policy if exists %I on %I.%I', r.policyname, r.schemaname, r.tablename);
  end loop;
end $$;

-- workspaces stub
create policy workspaces_select on public.workspaces
  for select to authenticated
  using (module13_private.has_workspace_access(id));
create policy workspaces_insert on public.workspaces
  for insert to authenticated
  with check (owner_id = (select auth.uid()));
create policy workspaces_update on public.workspaces
  for update to authenticated
  using (owner_id = (select auth.uid()))
  with check (owner_id = (select auth.uid()));
create policy workspaces_delete on public.workspaces
  for delete to authenticated
  using (owner_id = (select auth.uid()));

-- generic tenant policies for project-scoped operational tables
create policy feedback_sources_select on public.feedback_sources
  for select to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and (dataset_type = 'owned' or module13_private.has_competitor_access())
  );
create policy feedback_sources_insert on public.feedback_sources
  for insert to authenticated
  with check (
    module13_private.has_project_access(workspace_id, project_id)
    and (dataset_type = 'owned' or module13_private.has_competitor_access())
  );
create policy feedback_sources_update on public.feedback_sources
  for update to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and (dataset_type = 'owned' or module13_private.has_competitor_access())
  )
  with check (
    module13_private.has_project_access(workspace_id, project_id)
    and (dataset_type = 'owned' or module13_private.has_competitor_access())
  );
create policy feedback_sources_delete on public.feedback_sources
  for delete to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and (dataset_type = 'owned' or module13_private.has_competitor_access())
  );

create policy feedback_items_select on public.feedback_items
  for select to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and module13_private.source_is_searchable(source_id)
    and status <> 'hidden'
    and (dataset_type = 'owned' or module13_private.has_competitor_access())
  );
create policy feedback_items_insert on public.feedback_items
  for insert to authenticated
  with check (
    module13_private.has_project_access(workspace_id, project_id)
    and (dataset_type = 'owned' or module13_private.has_competitor_access())
  );
create policy feedback_items_update on public.feedback_items
  for update to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and (dataset_type = 'owned' or module13_private.has_competitor_access())
  )
  with check (
    module13_private.has_project_access(workspace_id, project_id)
    and (dataset_type = 'owned' or module13_private.has_competitor_access())
  );
create policy feedback_items_delete on public.feedback_items
  for delete to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and (dataset_type = 'owned' or module13_private.has_competitor_access())
  );

create policy import_errors_select on public.import_errors
  for select to authenticated
  using (module13_private.has_project_access(workspace_id, project_id));
create policy import_errors_insert on public.import_errors
  for insert to authenticated
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy import_errors_update on public.import_errors
  for update to authenticated
  using (module13_private.has_project_access(workspace_id, project_id))
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy import_errors_delete on public.import_errors
  for delete to authenticated
  using (module13_private.has_project_access(workspace_id, project_id));

create policy feedback_translations_select on public.feedback_translations
  for select to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and exists (
      select 1
      from public.feedback_items i
      where i.id = feedback_id
        and i.status <> 'hidden'
        and module13_private.source_is_searchable(i.source_id)
        and (i.dataset_type = 'owned' or module13_private.has_competitor_access())
    )
  );
create policy feedback_translations_insert on public.feedback_translations
  for insert to authenticated
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy feedback_translations_update on public.feedback_translations
  for update to authenticated
  using (module13_private.has_project_access(workspace_id, project_id))
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy feedback_translations_delete on public.feedback_translations
  for delete to authenticated
  using (module13_private.has_project_access(workspace_id, project_id));

create policy feedback_translation_cache_select on public.feedback_translation_cache
  for select to authenticated
  using (module13_private.has_workspace_access(workspace_id));
create policy feedback_translation_cache_insert on public.feedback_translation_cache
  for insert to authenticated
  with check (module13_private.has_workspace_access(workspace_id));
create policy feedback_translation_cache_update on public.feedback_translation_cache
  for update to authenticated
  using (module13_private.has_workspace_access(workspace_id))
  with check (module13_private.has_workspace_access(workspace_id));
create policy feedback_translation_cache_delete on public.feedback_translation_cache
  for delete to authenticated
  using (module13_private.has_workspace_access(workspace_id));

create policy translation_glossary_terms_select on public.translation_glossary_terms
  for select to authenticated
  using (
    module13_private.has_workspace_access(workspace_id)
    and (project_id is null or module13_private.has_project_access(workspace_id, project_id))
  );
create policy translation_glossary_terms_insert on public.translation_glossary_terms
  for insert to authenticated
  with check (
    module13_private.has_workspace_access(workspace_id)
    and (project_id is null or module13_private.has_project_access(workspace_id, project_id))
  );
create policy translation_glossary_terms_update on public.translation_glossary_terms
  for update to authenticated
  using (
    module13_private.has_workspace_access(workspace_id)
    and (project_id is null or module13_private.has_project_access(workspace_id, project_id))
  )
  with check (
    module13_private.has_workspace_access(workspace_id)
    and (project_id is null or module13_private.has_project_access(workspace_id, project_id))
  );
create policy translation_glossary_terms_delete on public.translation_glossary_terms
  for delete to authenticated
  using (
    module13_private.has_workspace_access(workspace_id)
    and (project_id is null or module13_private.has_project_access(workspace_id, project_id))
  );

create policy voice_recordings_select on public.voice_recordings
  for select to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and (source_id is null or module13_private.source_is_searchable(source_id))
  );
create policy voice_recordings_insert on public.voice_recordings
  for insert to authenticated
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy voice_recordings_update on public.voice_recordings
  for update to authenticated
  using (module13_private.has_project_access(workspace_id, project_id))
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy voice_recordings_delete on public.voice_recordings
  for delete to authenticated
  using (module13_private.has_project_access(workspace_id, project_id));

create policy voice_transcripts_select on public.voice_transcripts
  for select to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and exists (
      select 1
      from public.voice_recordings r
      where r.id = recording_id
        and (r.source_id is null or module13_private.source_is_searchable(r.source_id))
    )
  );
create policy voice_transcripts_insert on public.voice_transcripts
  for insert to authenticated
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy voice_transcripts_update on public.voice_transcripts
  for update to authenticated
  using (module13_private.has_project_access(workspace_id, project_id))
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy voice_transcripts_delete on public.voice_transcripts
  for delete to authenticated
  using (module13_private.has_project_access(workspace_id, project_id));

create policy pii_rules_select on public.pii_rules
  for select to authenticated
  using (
    module13_private.has_workspace_access(workspace_id)
    and (project_id is null or module13_private.has_project_access(workspace_id, project_id))
  );
create policy pii_rules_insert on public.pii_rules
  for insert to authenticated
  with check (
    module13_private.has_workspace_access(workspace_id)
    and (project_id is null or module13_private.has_project_access(workspace_id, project_id))
  );
create policy pii_rules_update on public.pii_rules
  for update to authenticated
  using (
    module13_private.has_workspace_access(workspace_id)
    and (project_id is null or module13_private.has_project_access(workspace_id, project_id))
  )
  with check (
    module13_private.has_workspace_access(workspace_id)
    and (project_id is null or module13_private.has_project_access(workspace_id, project_id))
  );
create policy pii_rules_delete on public.pii_rules
  for delete to authenticated
  using (
    module13_private.has_workspace_access(workspace_id)
    and (project_id is null or module13_private.has_project_access(workspace_id, project_id))
  );

create policy redaction_audit_select on public.redaction_audit
  for select to authenticated
  using (
    module13_private.has_workspace_access(workspace_id)
    and module13_private.is_privileged_compliance()
  );
create policy redaction_audit_insert on public.redaction_audit
  for insert to authenticated
  with check (module13_private.has_workspace_access(workspace_id));
create policy redaction_audit_update on public.redaction_audit
  for update to authenticated
  using (false)
  with check (false);
create policy redaction_audit_delete on public.redaction_audit
  for delete to authenticated
  using (module13_private.is_privileged_compliance());

create policy pii_vault_encrypted_select on public.pii_vault_encrypted
  for select to authenticated
  using (
    module13_private.has_workspace_access(workspace_id)
    and module13_private.is_privileged_compliance()
    and expires_at > now()
  );
create policy pii_vault_encrypted_insert on public.pii_vault_encrypted
  for insert to authenticated
  with check (
    module13_private.has_workspace_access(workspace_id)
    and module13_private.is_privileged_compliance()
  );
create policy pii_vault_encrypted_update on public.pii_vault_encrypted
  for update to authenticated
  using (
    module13_private.has_workspace_access(workspace_id)
    and module13_private.is_privileged_compliance()
  )
  with check (
    module13_private.has_workspace_access(workspace_id)
    and module13_private.is_privileged_compliance()
  );
create policy pii_vault_encrypted_delete on public.pii_vault_encrypted
  for delete to authenticated
  using (
    module13_private.has_workspace_access(workspace_id)
    and module13_private.is_privileged_compliance()
  );

create policy product_catalog_skus_select on public.product_catalog_skus
  for select to authenticated
  using (module13_private.has_project_access(workspace_id, project_id));
create policy product_catalog_skus_insert on public.product_catalog_skus
  for insert to authenticated
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy product_catalog_skus_update on public.product_catalog_skus
  for update to authenticated
  using (module13_private.has_project_access(workspace_id, project_id))
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy product_catalog_skus_delete on public.product_catalog_skus
  for delete to authenticated
  using (module13_private.has_project_access(workspace_id, project_id));

create policy eligible_order_cohorts_select on public.eligible_order_cohorts
  for select to authenticated
  using (module13_private.has_project_access(workspace_id, project_id));
create policy eligible_order_cohorts_insert on public.eligible_order_cohorts
  for insert to authenticated
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy eligible_order_cohorts_update on public.eligible_order_cohorts
  for update to authenticated
  using (module13_private.has_project_access(workspace_id, project_id))
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy eligible_order_cohorts_delete on public.eligible_order_cohorts
  for delete to authenticated
  using (module13_private.has_project_access(workspace_id, project_id));

create policy product_returns_select on public.product_returns
  for select to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and dataset_type = 'owned'
  );
create policy product_returns_insert on public.product_returns
  for insert to authenticated
  with check (
    module13_private.has_project_access(workspace_id, project_id)
    and dataset_type = 'owned'
  );
create policy product_returns_update on public.product_returns
  for update to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and dataset_type = 'owned'
  )
  with check (
    module13_private.has_project_access(workspace_id, project_id)
    and dataset_type = 'owned'
  );
create policy product_returns_delete on public.product_returns
  for delete to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and dataset_type = 'owned'
  );

create policy competitor_datasets_select on public.competitor_datasets
  for select to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and module13_private.has_competitor_access()
  );
create policy competitor_datasets_insert on public.competitor_datasets
  for insert to authenticated
  with check (
    module13_private.has_project_access(workspace_id, project_id)
    and module13_private.has_competitor_access()
  );
create policy competitor_datasets_update on public.competitor_datasets
  for update to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and module13_private.has_competitor_access()
  )
  with check (
    module13_private.has_project_access(workspace_id, project_id)
    and module13_private.has_competitor_access()
  );
create policy competitor_datasets_delete on public.competitor_datasets
  for delete to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and module13_private.has_competitor_access()
  );

create policy feedback_fts_documents_select on public.feedback_fts_documents
  for select to authenticated
  using (
    module13_private.has_project_access(workspace_id, project_id)
    and (source_id is null or module13_private.source_is_searchable(source_id))
    and (dataset_type = 'owned' or module13_private.has_competitor_access())
  );
create policy feedback_fts_documents_insert on public.feedback_fts_documents
  for insert to authenticated
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy feedback_fts_documents_update on public.feedback_fts_documents
  for update to authenticated
  using (module13_private.has_project_access(workspace_id, project_id))
  with check (module13_private.has_project_access(workspace_id, project_id));
create policy feedback_fts_documents_delete on public.feedback_fts_documents
  for delete to authenticated
  using (module13_private.has_project_access(workspace_id, project_id));

-- Grants: this project still auto-grants public tables. Revoke anon, keep authenticated least privilege.
do $$
declare
  t text;
begin
  foreach t in array array[
    'workspaces','feedback_sources','feedback_items','import_errors',
    'feedback_translations','feedback_translation_cache','translation_glossary_terms',
    'voice_recordings','voice_transcripts','pii_rules','redaction_audit',
    'pii_vault_encrypted','product_catalog_skus','eligible_order_cohorts',
    'product_returns','competitor_datasets','feedback_fts_documents'
  ]
  loop
    execute format('revoke all on table public.%I from anon, authenticated, public', t);
    execute format('grant select, insert, update, delete on table public.%I to authenticated', t);
    execute format('grant select, insert, update, delete on table public.%I to service_role', t);
  end loop;
end $$;

-- Vault is never granted to anon. Authenticated still needs table grant; RLS denies non-privileged roles.
revoke all on table public.pii_vault_encrypted from anon, public;

-- ---------------------------------------------------------------------------
-- Private storage bucket for voice audio. DB stores keys only.
-- ---------------------------------------------------------------------------

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'voice-recordings',
  'voice-recordings',
  false,
  104857600,
  array['audio/wav', 'audio/x-wav', 'audio/mpeg', 'audio/mp4', 'audio/ogg', 'audio/webm']
)
on conflict (id) do update
set public = excluded.public,
    file_size_limit = excluded.file_size_limit,
    allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists voice_recordings_storage_select on storage.objects;
drop policy if exists voice_recordings_storage_insert on storage.objects;
drop policy if exists voice_recordings_storage_update on storage.objects;
drop policy if exists voice_recordings_storage_delete on storage.objects;

create policy voice_recordings_storage_select
on storage.objects for select to authenticated
using (
  bucket_id = 'voice-recordings'
  and module13_private.has_workspace_access(((storage.foldername(name))[1])::uuid)
);

create policy voice_recordings_storage_insert
on storage.objects for insert to authenticated
with check (
  bucket_id = 'voice-recordings'
  and module13_private.has_workspace_access(((storage.foldername(name))[1])::uuid)
);

create policy voice_recordings_storage_update
on storage.objects for update to authenticated
using (
  bucket_id = 'voice-recordings'
  and module13_private.has_workspace_access(((storage.foldername(name))[1])::uuid)
)
with check (
  bucket_id = 'voice-recordings'
  and module13_private.has_workspace_access(((storage.foldername(name))[1])::uuid)
);

create policy voice_recordings_storage_delete
on storage.objects for delete to authenticated
using (
  bucket_id = 'voice-recordings'
  and module13_private.has_workspace_access(((storage.foldername(name))[1])::uuid)
);

commit;
