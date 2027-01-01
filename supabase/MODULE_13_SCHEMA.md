# Module 13 Schema: Feedback Collection & Analysis

This document describes every Module 13 database object created for governed feedback ingestion and privacy. The live database is PostgreSQL 17.12. The plan targeted PostgreSQL 16 features; `tsvector` FTS is implemented.

Migrations:

- `supabase/migrations/20261228100000_module13_feedback_collection.sql`
- `supabase/migrations/20261228100000_module13_feedback_collection.down.sql`

Applied through the IPv4 session pooler on port 5432. No secrets are recorded here.

## Inspection findings

Local project before this work:

- No application source, ORM models, or `supabase/` folder
- Env var names only: `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`, `DATABASE_URL`, `SUPABASE_SECRET_KEY`
- `DATABASE_URL` already pointed at the session pooler (`*.pooler.supabase.com:5432`), not the direct `db.<project>.supabase.co` host

Live database before this work:

- Schemas: `auth`, `extensions`, `graphql`, `graphql_public`, `public`, `realtime`, `storage`, `vault`
- Extensions: `pgcrypto`, `uuid-ossp`, `supabase_vault`, `pg_stat_statements`, `plpgsql`
- Public tables were an SEO/crawler model: `users`, `projects`, `websites`, `domains`, crawl/keyword tables
- `public.projects` existed (`id uuid`, `owner_id` → `public.users.id`)
- `public.users` existed and was **not** linked to `auth.users`
- No `workspaces` table and no `workspace_id` column anywhere
- No Module 13 tables
- RLS was enabled on existing public tables, but those tables had **no policies**
- Storage buckets: none
- `auth.users` row count: 0

## Reused objects

| Object | Why reused |
| --- | --- |
| `public.projects` | Existing tenant/project parent. `project_id` FKs point here. |
| `public.users` | Existing user parent. Workspace stub `owner_id` points here. |
| `auth.uid()` / `auth.jwt()` | Existing Supabase Auth helpers for RLS. |
| `storage` schema | Existing object store. Plan named DigitalOcean Spaces; this project uses Supabase Storage. |
| `vault` / `supabase_vault` | Existing secrets vault. Module 13 stores only `auth_ref`. |
| `extensions.pgcrypto` | Already installed. |

## Platform stubs created because parents were missing

These are **not** Module 18 RBAC.

### `public.workspaces` (platform stub)

Plan assumed `workspace_id` parents. None existed, so a minimal stub was required for foreign keys.

| Column | Type | Null | Default | Why |
| --- | --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` | Stub PK |
| `name` | text | NO | | Human label |
| `owner_id` | uuid | YES | | FK → `public.users(id)` ON DELETE SET NULL. Matches existing project ownership style. |
| `recording_consent_enabled` | boolean | NO | `false` | 13.3 workspace recording consent flag |
| `created_at` | timestamptz | NO | `now()` | Audit |
| `updated_at` | timestamptz | NO | `now()` | Audit |

- PK: `workspaces_pkey (id)`
- FK: `workspaces_owner_id_fkey`
- RLS: enabled + forced
- Policies:
  - `workspaces_select` TO authenticated USING `has_workspace_access(id)`
  - `workspaces_insert` WITH CHECK `owner_id = auth.uid()`
  - `workspaces_update` USING/WITH CHECK `owner_id = auth.uid()`
  - `workspaces_delete` USING `owner_id = auth.uid()`
- Trigger: `workspaces_set_updated_at`

Assumption: `public.users.id` may later be aligned with `auth.users.id`. Until Module 18 exists, JWT `app_metadata.workspace_id` is the primary tenant claim.

### `public.projects.workspace_id` (platform stub column)

- Type uuid, nullable, FK → `public.workspaces(id)` ON DELETE RESTRICT
- Index: `idx_projects_workspace_id`
- Added so Module 13 rows can bind a project to a workspace. Existing crawler projects had no workspace.

## Private helper schema `module13_private`

Not exposed to the Data API. Holds RLS helpers and triggers.

| Function | Security | Purpose |
| --- | --- | --- |
| `set_updated_at()` | invoker | Maintain `updated_at` |
| `jwt_app_metadata()` | invoker | Read JWT `app_metadata` only. Never `user_metadata`. |
| `jwt_workspace_id()` | invoker | Server-side tenant claim |
| `jwt_project_id()` | invoker | Server-side project claim |
| `jwt_roles()` | invoker | Roles from `app_metadata.roles` or `app_metadata.role` |
| `is_privileged_compliance()` | invoker | True for `compliance`, `support`, or `admin` |
| `has_competitor_access()` | invoker | True for `competitor_access` claim or `competitor_analyst`/`admin` |
| `has_workspace_access(uuid)` | definer | Tenant check. Definer because existing `projects` RLS has no policies. Still requires `auth.uid()`. |
| `has_project_access(uuid, uuid)` | definer | Project/tenant check from JWT claims, else existing `projects.owner_id` |
| `source_is_searchable(uuid)` | definer | False when source is revoked |
| `sync_feedback_item_fts()` | definer | Keep FTS docs in sync with redacted feedback |
| `sync_translation_fts()` | definer | Keep FTS docs in sync with translations |
| `sync_transcript_fts()` | definer | Keep FTS docs in sync with non-FAILED transcripts |
| `handle_source_revoke_or_delete()` | definer | Hide items and delete FTS docs on revoke/delete |
| `purge_expired_vault_rows()` | definer | TTL helper for vault expiry. No scheduler was created. |

JWT claims expected later from Module 18, all in `app_metadata`:

- `workspace_id`
- `project_id` (optional; if present it must match)
- `role` or `roles`
- `competitor_access`

If those claims are absent, access falls back to `projects.owner_id = auth.uid()`. If neither claim nor ownership matches, RLS denies the row.

## Module 13 tables

All Module 13 tables live in schema `public`. Every operational table has RLS enabled and forced. `anon` has no grants.

Common added columns, unless noted: `created_at`, `updated_at`. UUID PKs follow the existing project convention.

---

### 1. `public.feedback_sources` — 13.1 / CH-I01

Purpose: one front door for CSV/JSON, internal streams, MCP connectors, and authorized APIs. Revoking a source hides restricted text from search immediately.

Specified keys: `workspace_id`, `project_id`, `id`.

| Column | Type | Null | Default | Specified? |
| --- | --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` | yes (key) |
| `workspace_id` | uuid | NO | | yes |
| `project_id` | uuid | NO | | yes |
| `type` | text | NO | | yes |
| `auth_ref` | text | YES | | yes; vault pointer, never a token |
| `status` | text | NO | `'active'` | yes; values filled |
| `cursor_state` | jsonb | NO | `'{}'` | yes; app advances only after commit |
| `last_sync_at` | timestamptz | YES | | yes |
| `revoked_at` | timestamptz | YES | | yes |
| `dataset_type` | text | NO | `'owned'` | added so competitor sources stay isolated |
| `display_name` | text | YES | | added label |
| `created_at` | timestamptz | NO | `now()` | added |
| `updated_at` | timestamptz | NO | `now()` | added |

Constraints:

- PK `id`
- FK `workspace_id` → `workspaces`
- FK `project_id` → `projects` ON DELETE CASCADE
- CHECK `type IN ('csv','json','mcp','oauth','internal')`. Plan registry listed csv/mcp/oauth; 13.1 narrative also requires JSON and internal module streams.
- CHECK `status IN ('active','paused','error','revoked')` (values unspecified)
- CHECK `dataset_type IN ('owned','competitor')`
- CHECK `auth_ref` rejects obvious token-looking values
- CHECK revoked sources have `status = 'revoked'` and `revoked_at` set

Indexes: tenant `(workspace_id, project_id)`, `project_id`, partial active sources.

RLS policies TO authenticated:

- SELECT/INSERT/UPDATE/DELETE require `has_project_access(workspace_id, project_id)` and owned-or-competitor permission.

Triggers: `updated_at`; `feedback_sources_revoke_aud` hides child items and deletes FTS documents.

---

### 2. `public.feedback_items` — 13.1, 13.4, 13.5

Purpose: canonical redacted feedback. Idempotent upsert on `(project_id, source_id, external_id)`. Owned and competitor rows never mix.

| Column | Type | Null | Default | Specified? |
| --- | --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` | yes |
| `workspace_id` | uuid | NO | | yes |
| `project_id` | uuid | NO | | yes |
| `source_id` | uuid | NO | | added; required by unique key |
| `external_id` | text | NO | | added; required by unique key |
| `dataset_type` | text | NO | | yes; CHECK `owned`/`competitor` |
| `observed_at` | timestamptz | YES | | yes |
| `redacted_original` | text | NO | | yes; never raw PII |
| `lang` | text | YES | | yes |
| `status` | text | NO | `'accepted'` | yes; values filled |
| `metadata_json` | jsonb | NO | `'{}'` | yes; timestamp, channel, SKU, region, app version, tier |
| `analysis_status` | text | NO | `'pending'` | added Module 14 enqueue hook only |
| `search_tsv` | tsvector | YES | generated from `redacted_original` | added FTS |
| `created_at` / `updated_at` | timestamptz | NO | `now()` | added |

Constraints:

- PK `id`
- UNIQUE `(project_id, source_id, external_id)`
- CHECK `dataset_type IN ('owned','competitor')`
- CHECK `status IN ('accepted','hidden','quarantined')`
- CHECK `analysis_status IN ('pending','queued','complete','skipped')`
- CHECK `lang` in `en`, `ur`, `ur-latn`, `ar`, `es`, `fr`, `unknown` when present. Roman Urdu stored as `ur-latn`.
- FKs to workspaces, projects, sources. Source delete cascades.

Indexes: tenant, `source_id`, dataset, pending analysis, GIN `search_tsv`, GIN `metadata_json`.

RLS SELECT hides revoked sources, `hidden` rows, and competitor rows without competitor permission. Writes require tenant + dataset permission.

13.2: `redacted_original` is preserved after translation. Language correction updates `lang` / translation rows, not the original text.

---

### 3. `public.import_errors` — 13.1

Plan named the table and required exact row-level reject reasons. Columns were unspecified.

| Column | Type | Null | Default | Why |
| --- | --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` | PK |
| `workspace_id` | uuid | NO | | tenant |
| `project_id` | uuid | NO | | tenant |
| `source_id` | uuid | NO | | source/import identity |
| `import_batch_id` | uuid | NO | | one import run |
| `row_number` | integer | YES | | CSV/JSON row |
| `external_id` | text | YES | | source record id |
| `error_code` | text | NO | | `empty`, `malformed`, `spam`, `irrelevant`, `schema`, `pii_uncertain` |
| `error_reason` | text | NO | | exact raw-safe reason; no PII |
| `created_at` | timestamptz | NO | `now()` | required |

CHECK: `row_number` or `external_id` must be present. Acceptance behavior 100 eligible + 3 malformed → 97 accepted items + 3 error rows is an application contract on this table.

RLS: tenant project access. Source delete cascades.

---

### 4. `public.feedback_translations` — 13.2 / CH-M01

Purpose: shared-language translation beside preserved redacted original. Languages: English, Urdu, Roman Urdu, Arabic, Spanish, French.

PK: `(workspace_id, feedback_id, target_lang)` as specified.

| Column | Type | Null | Default | Specified? |
| --- | --- | --- | --- | --- |
| `workspace_id` | uuid | NO | | yes |
| `project_id` | uuid | NO | | added tenant helper |
| `feedback_id` | uuid | NO | | yes; FK → `feedback_items` ON DELETE CASCADE |
| `target_lang` | text | NO | | yes |
| `source_lang` | text | NO | | yes |
| `lang_conf` | numeric(5,4) | YES | | yes |
| `engine_ver` | text | NO | | yes |
| `translated_text` | text | NO | | yes; redacted |
| `reviewer_corrected` | boolean | NO | `false` | yes |
| `pii_verified` | boolean | NO | `false` | added; 13.2 requires re-scan of translated text |
| `search_tsv` | tsvector | YES | generated | added FTS |
| `created_at` / `updated_at` | timestamptz | NO | `now()` | `updated_at` specified |

RLS SELECT requires visible parent item and non-revoked source.

---

### 5. `public.feedback_translation_cache` — 13.2

Plan specified key `(sha256_text, source_lang, target_lang, engine_version)` but **not the table name**. Created as `feedback_translation_cache`.

| Column | Type | Null | Default |
| --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` |
| `workspace_id` | uuid | NO | |
| `sha256_text` | text | NO | |
| `source_lang` | text | NO | |
| `target_lang` | text | NO | |
| `engine_version` | text | NO | |
| `translated_text` | text | NO | |
| `created_at` / `updated_at` | timestamptz | NO | `now()` |

UNIQUE `(workspace_id, sha256_text, source_lang, target_lang, engine_version)`. Cache stores redacted translated text only. RLS: workspace access.

---

### 6. `public.translation_glossary_terms` — 13.2

Plan required a tenant glossary lookup / locked brand glossary, but **not the table name or columns**. Module 16 `memory_items` was not created.

| Column | Type | Null | Default |
| --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` |
| `workspace_id` | uuid | NO | |
| `project_id` | uuid | YES | workspace-wide if null |
| `source_lang` | text | NO | |
| `target_lang` | text | NO | |
| `source_term` | text | NO | |
| `locked_translation` | text | NO | |
| `locked` | boolean | NO | `true` |
| `created_at` / `updated_at` | timestamptz | NO | `now()` |

UNIQUE `(workspace_id, source_lang, target_lang, source_term)`. RLS: workspace access, plus project access when `project_id` is set.

---

### 7. `public.voice_recordings` — 13.3 / CH-M02

Plan named the table. Columns were unspecified. Metadata only; no audio bytes.

| Column | Type | Null | Default | Why |
| --- | --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` | PK |
| `workspace_id` / `project_id` | uuid | NO | | tenant |
| `source_id` | uuid | YES | | optional source link |
| `consent_granted` | boolean | NO | | workspace consent evidence |
| `permission_granted` | boolean | NO | | authorized call permission |
| `consent_evidence_ref` | text | YES | | non-PII evidence pointer |
| `object_key` | text | YES | | private storage key |
| `mime_type` | text | YES | | MIME validation |
| `byte_size` | bigint | YES | | size validation |
| `duration_ms` | integer | YES | | duration validation |
| `ingestion_mode` | text | NO | | `live_stt` or `imported_transcript` |
| `status` | text | NO | `'pending'` | lifecycle |
| `created_at` / `updated_at` | timestamptz | NO | `now()` | |

Checks:

- accepted rows require consent + permission
- accepted live STT rows require object key, MIME, size, duration
- imported transcripts are labeled `imported_transcript`, not live STT

Storage mapping: plan named DigitalOcean Spaces. This project had Supabase Storage and no buckets, so private bucket `voice-recordings` was created. `object_key` / `spaces_key` store the object path `{workspace_id}/...`.

---

### 8. `public.voice_transcripts` — 13.3, later 15.2

PK: `(workspace_id, recording_id, seg_idx)`.

| Column | Type | Null | Default | Specified? |
| --- | --- | --- | --- | --- |
| `workspace_id` | uuid | NO | | yes |
| `project_id` | uuid | NO | | added tenant helper |
| `recording_id` | uuid | NO | | yes; FK cascade |
| `seg_idx` | integer | NO | | yes |
| `spaces_key` | text | YES | | yes; name kept, maps to Supabase Storage |
| `engine` | text | NO | | yes; `vosk`/`gpt`, plus `imported` |
| `start_ms` / `end_ms` | integer | YES | | yes |
| `redacted_text` | text | YES | | yes |
| `quality` | numeric(5,4) | YES | | yes |
| `confidence` | numeric(5,4) | YES | | added; narrative required per-chunk confidence |
| `status` | text | NO | `'pending'` | yes; includes `FAILED` |
| `search_tsv` | tsvector | YES | generated | added FTS |
| `created_at` / `updated_at` | timestamptz | NO | `now()` | added |

FAILED chunks stay `FAILED` and are excluded from FTS. They are never rewritten as neutral. Module 15 survey tables were not created. 15.2 will reuse this pipeline later.

---

### 9. `public.pii_rules` — 13.4 / CH-I02

Plan named the table for tenant custom PII / order-account regexes. Columns unspecified.

| Column | Type | Null | Default |
| --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` |
| `workspace_id` | uuid | NO | |
| `project_id` | uuid | YES | |
| `name` | text | NO | |
| `entity_type` | text | NO | PERSON/EMAIL/PHONE/CARD/IBAN/ORDER_ID/ACCOUNT_ID/CUSTOM |
| `pattern` | text | NO | regex only |
| `enabled` | boolean | NO | `true` |
| `created_at` / `updated_at` | timestamptz | NO | `now()` |

No seed data. Never store example raw customer PII.

---

### 10. `public.redaction_audit` — 13.4

Audit metadata only. Vault reveal is audited. Subject deletion is recorded here; application purge removes vault + derived rows.

| Column | Type | Null | Default |
| --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` |
| `workspace_id` | uuid | NO | |
| `project_id` | uuid | YES | |
| `actor_id` | uuid | YES | |
| `action` | text | NO | redact/verify/vault_store/vault_reveal/subject_delete/quarantine |
| `feedback_id` | uuid | YES | |
| `token_id` | uuid | YES | |
| `entity_types` | text[] | NO | `'{}'` |
| `created_at` | timestamptz | NO | `now()` |

No raw PII and no ciphertext columns. SELECT/DELETE limited to compliance/support/admin. UPDATE denied (`false`) so audit rows stay immutable.

---

### 11. `public.pii_vault_encrypted` — optional 13.4 / CH-I02

PK: `(workspace_id, token_id)`.

| Column | Type | Null | Default | Specified? |
| --- | --- | --- | --- | --- |
| `workspace_id` | uuid | NO | | yes |
| `token_id` | uuid | NO | `gen_random_uuid()` | yes |
| `project_id` | uuid | YES | | added tenant helper |
| `feedback_id` | uuid | NO | | yes; FK cascade |
| `entity_type` | text | NO | | yes |
| `aes256_ciphertext` | bytea | NO | | yes |
| `expires_at` | timestamptz | NO | | yes |
| `created_at` | timestamptz | NO | `now()` | added |

Rules:

- Optional, segregated, AES-256, TTL-expiring
- RLS SELECT/INSERT/UPDATE/DELETE require `is_privileged_compliance()`
- SELECT also requires `expires_at > now()`
- No FTS index
- Analytics placeholders remain `[PERSON_1]`, `[EMAIL_1]`, `[PHONE_1]`, `[ORDER_ID_1]`
- `anon` has no grant. Normal analytics/search roles fail the compliance predicate.

---

### 12. `public.product_catalog_skus` — 13.5 / CH-I08

Plan named the SKU validation lookup. Columns filled for SKU, variant, size, and defect/damage codes.

| Column | Type | Null | Default |
| --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` |
| `workspace_id` / `project_id` | uuid | NO | |
| `sku` | text | NO | |
| `variant` | text | YES | |
| `size` | text | YES | |
| `defect_codes` | text[] | NO | `'{}'` |
| `active` | boolean | NO | `true` |
| `created_at` / `updated_at` | timestamptz | NO | `now()` |

Unique natural key: `(project_id, sku, coalesce(variant,''), coalesce(size,''))`.

---

### 13. `public.eligible_order_cohorts` — 13.5 gap fill

Plan required `eligible_orders` / `eligible_cohort_id` for return-rate math and did **not** name the denominator table.

| Column | Type | Null | Default |
| --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` |
| `workspace_id` / `project_id` | uuid | NO | |
| `sku` / `variant` / `size` | text | YES | |
| `cohort_label` | text | YES | |
| `window_start` / `window_end` | timestamptz | YES | |
| `eligible_orders` | integer | YES | **no default 0**; missing stays NULL |
| `created_at` / `updated_at` | timestamptz | NO | `now()` |

Return rate remains `100 * returned_orders / eligible_orders` for identical owned cohort/date windows. If `eligible_orders` is NULL or 0, the application must return NULL, matching the plan.

---

### 14. `public.product_returns` — 13.5

Keys: `workspace_id`, `project_id`, `id`.

| Column | Type | Null | Default | Specified? |
| --- | --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` | yes |
| `workspace_id` / `project_id` | uuid | NO | | yes |
| `catalog_sku_id` | uuid | YES | | added FK to catalog |
| `sku` / `variant` / `size` / `defect_code` | text | YES | | yes; missing stays NULL |
| `order_id` | text | YES | | yes |
| `returned_at` | timestamptz | YES | | yes |
| `eligible_cohort_id` | uuid | YES | | yes; FK → cohorts |
| `qa_task_id` | uuid | YES | | yes; nullable Module 16 hook only |
| `dataset_type` | text | NO | `'owned'` | added; CHECK owned only |
| `created_at` / `updated_at` | timestamptz | NO | `now()` | added |

RLS: owned project rows only. Competitor private sales/return rates are not stored.

---

### 15. `public.competitor_datasets` — 13.5

Plan named the table for isolated permitted public competitor reviews. Columns unspecified.

| Column | Type | Null | Default |
| --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` |
| `workspace_id` / `project_id` | uuid | NO | |
| `source_id` | uuid | YES | |
| `name` | text | NO | |
| `permission_scope` | text | NO | `'competitor_analyst'` |
| `license_note` | text | YES | |
| `created_at` / `updated_at` | timestamptz | NO | `now()` |

RLS requires `has_competitor_access()`. Competitor reviews also use `feedback_items.dataset_type = 'competitor'`. No rival sales or return-rate columns.

---

### 16. `public.feedback_fts_documents` — FTS gap fill

Plan required tenant-scoped `tsvector` FTS over redacted text and immediate hide on source revoke. It did not name a documents table.

| Column | Type | Null | Default |
| --- | --- | --- | --- |
| `id` | uuid | NO | `gen_random_uuid()` |
| `workspace_id` / `project_id` | uuid | NO | |
| `source_id` | uuid | YES | |
| `feedback_id` | uuid | YES | |
| `recording_id` | uuid | YES | |
| `seg_idx` | integer | YES | |
| `dataset_type` | text | NO | `'owned'` |
| `doc_kind` | text | NO | feedback/translation/transcript |
| `redacted_text` | text | NO | redacted only |
| `lang` | text | YES | |
| `search_tsv` | tsvector | YES | generated `simple` config |
| `created_at` | timestamptz | NO | `now()` |

GIN index on `search_tsv`. Revoke deletes these rows. SELECT RLS requires tenant access, searchable source, and competitor permission when needed.

FTS uses the `simple` configuration because the corpus includes Urdu, Roman Urdu, and Arabic. English/Spanish/French stemming configs exist but would fragment multilingual search.

## Storage bucket

`storage.buckets`:

- id/name: `voice-recordings`
- public: false
- file_size_limit: 104857600 (100 MiB assumption; plan required size validation but gave no number)
- allowed MIME: wav, mpeg, mp4, ogg, webm

Storage policies on `storage.objects` for authenticated users require the first path folder to be a workspace UUID the caller can access. Short TTL deletion is an application/storage lifecycle job; the DB stores keys and recording status `expired`.

## Grants

For every Module 13 table:

- REVOKE ALL from `anon`, `authenticated`, `public`
- GRANT SELECT/INSERT/UPDATE/DELETE to `authenticated` and `service_role`
- RLS then decides rows

`service_role` bypasses RLS and must be used only by trusted server ingestion after in-memory redaction.

## Privacy verification

Analytics/search tables store redacted text only:

- `feedback_items.redacted_original`
- `feedback_translations.translated_text`
- `voice_transcripts.redacted_text`
- `feedback_fts_documents.redacted_text`

No columns named raw text, email, phone, OAuth token, or audio bytes exist on those tables. Ciphertext exists only on `pii_vault_encrypted`.

Smoke checks run in a rolled-back transaction:

- upsert on `(project_id, source_id, external_id)` kept one row
- invalid `dataset_type` rejected
- competitor `product_returns` rejected
- invalid transcript engine rejected
- source revoke set item status `hidden` and deleted FTS documents
- missing `eligible_orders` remained NULL

## Dependencies left unimplemented

| Module | Remaining dependency |
| --- | --- |
| 12 | May later emit permitted transcripts into Module 13. No Module 12 tables created. |
| 14 | Will classify stored feedback/return comments. Only `feedback_items.analysis_status` hook exists. No classification/taxonomy tables. |
| 15 | Surveys will enter the same intake/PII path. 15.2 will reuse `voice_transcripts`. No survey tables. |
| 16 | Will read redacted feedback and honor source revocation. `qa_task_id` is nullable only. No Action Center, memory, or graph tables. |
| 18 | Owns real RBAC, secrets vault UX, retention, JWT claim minting, and role-removal cascades. Current RLS uses JWT `app_metadata` plus existing `projects.owner_id`. |

## Objects refused / not invented

- Module 14–16 tables listed in the task
- Full Module 18 RBAC, membership, or role tables
- Duplicate `projects` / `users` tables
- DigitalOcean Spaces resources
- Raw PII columns on analytics tables
- OAuth token columns
- Competitor sales or return-rate tables
- Module 16 `memory_items` used as a glossary
- pgvector / embeddings tables

## Assumptions documented

1. UUID primary keys match existing `projects`/`users`.
2. Language codes: `en`, `ur`, `ur-latn` (Roman Urdu), `ar`, `es`, `fr`.
3. Source types include `json` and `internal` because 13.1 requires those intake paths.
4. Transcript engine `imported` labels pre-existing transcripts.
5. Voice bucket size limit 100 MiB is an operational default.
6. Cursor advance-after-commit is an application rule; the column comment records it.
7. `purge_expired_vault_rows()` exists, but no cron/job was created.
8. Existing `public.users` is not `auth.users`; Module 18 must align identity and mint JWT tenant claims.
