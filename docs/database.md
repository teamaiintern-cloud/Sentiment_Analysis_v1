# Database Schema (Dedicated Modules 13 & 14)

The canonical, idempotent schema lives in [`backend/migrations/001_modules_13_14_schema.sql`](../backend/migrations/001_modules_13_14_schema.sql), [`backend/migrations/002_module_13_5_catalog_qa.sql`](../backend/migrations/002_module_13_5_catalog_qa.sql), and [`backend/migrations/003_module_13_5_intelligent_resolution.sql`](../backend/migrations/003_module_13_5_intelligent_resolution.sql). It creates **only** identity tables (`users`, `workspaces`, `projects`) and **Modules 13 & 14** tables with zero references to external modules. See [module-13-5-pipeline.md](module-13-5-pipeline.md) for the complete Module 13.5 ER diagram and resolution contracts.

All tenant tables are scoped by `workspace_id` and `project_id`. Row-level security uses workspace/project membership (`has_project_access`) with **no RBAC role predicates** (`is_privileged_compliance` and `has_competitor_access` were removed).

## Identity Tables

| Table | Purpose | Key Columns |
|---|---|---|
| `users` | Authenticated Supabase users | `id`, `email`, `full_name` |
| `workspaces` | Tenant workspace | `id`, `owner_id`, `name` |
| `projects` | Tenant project | `id`, `workspace_id`, `owner_id`, `name` |

## Module 13 — Ingestion, Privacy, Translation & Returns

| Table | Purpose | Key Columns |
|---|---|---|
| `feedback_sources` | Import & text sources + local file metadata | `id`, `type` (`text`/`csv`/`json`/`mcp`/`oauth`/`internal`), `dataset_type` (`owned`/`competitor`), `display_name`, `file_name`, `file_size`, `file_path`, `row_counts` (JSONB), `status` (`active`/`revoked`) |
| `feedback_items` | Redacted feedback + 3-axis classification + overall sentiment | `id`, unique `(source_id, external_id)`, `dataset_type` (`owned`/`competitor`), `offering_type` (`physical_product`/`service`/`mixed`/`general_brand`), `record_type` (`feedback`/`return`), `competitor_name`, `product_sku`, `catalog_sku_id`, `redacted_original`, `lang`, `analysis_status` (`COMPLETED`/`FAILED`), `overall_sentiment`, `overall_confidence`, `analysis_tier` (`LOCAL`/`LLM_API`), `metadata_json` |
| `import_errors` | Quarantined malformed rows | `id`, `source_id`, `row_number`, `error_code`, PII-safe `error_reason` |
| `feedback_translations` | Non-English translations only | PK `(workspace_id, feedback_id, target_lang)`, `translated_text`, `provider`, `detected_lang` (never created for English `en` rows) |
| `feedback_translation_cache` | Deduplicated translation cache | `(workspace_id, text_hash, source_lang, target_lang, provider)` |
| `translation_glossary_terms` | Locked domain glossary | `source_term`, `target_term` |
| `pii_rules` | Custom tenant regex rules | `id`, `name`, `entity_type`, `pattern`, `enabled` |
| `pii_vault_encrypted` | Fernet-encrypted PII mappings | `token_id`, `feedback_id`, `entity_type`, `placeholder`, `ciphertext`, `expires_at`, `created_at` |
| `redaction_audit` | Entity-type-only audit log | `feedback_id`, `entity_types_json`, `redaction_count` (never stores raw PII) |
| `feedback_fts_documents` | Search index over redacted/English text | `feedback_id`, `dataset_type`, `search_text` |
| `product_categories` | Physical & service offering categories | `id`, `name`, `slug`, `offering_type` (`physical_product`/`service`), `description` |
| `product_catalog_skus` | Multi-brand owned SKU catalog & search aliases | `id`, `sku`, `company_name`, `brand`, `product_name`, `category_id`, `aliases` (JSONB), `variant`, `size`, `defect_codes`, `active` |
| `feedback_product_links` | M:N feedback-to-SKU & unmapped product links | `id`, `feedback_id`, `sku_id` (nullable), `raw_product_mention`, `sku_code`, `match_source`, `confidence`, partial unique `(feedback_id, sku_id) WHERE sku_id IS NOT NULL` |
| `product_order_cohorts` | Deterministic SKU order denominator windows | `id`, `sku_id`, `cohort_start`, `cohort_end`, `channel`, `eligible_orders >= 0`, unique `(workspace_id, project_id, sku_id, cohort_start, cohort_end, channel)` |
| `eligible_order_cohorts` | Legacy return-rate denominator (backwards-compatible) | `sku`, `eligible_orders`, `window_start`, `window_end` |
| `product_returns` | Owned returns only (`dataset_type='owned'`) | `sku`, `catalog_sku_id`, `order_id`, `variant`, `size`, `defect_code`, `defect_source` (`explicit`/`inferred_nlp`), `cohort_id`, `feedback_id`, `comment_redacted`, unique `(workspace_id, project_id, order_id, catalog_sku_id)` |
| `qa_tasks` | Traceable QA follow-up tasks | `id`, `sku`, `catalog_sku_id`, `defect_code`, `severity`, `status`, `return_rate_pct`, `linked_return_ids`, `linked_feedback_ids`, `evidence_quotes`, `resolved_at` |
| `competitor_datasets` | Isolated competitor import metadata | `source_id`, `name` |

## Module 14 — Hybrid Sentiment, Insights & Curation

| Table | Purpose | Key Columns |
|---|---|---|
| `taxonomy_versions` | Versioned aspect taxonomies | `version`, `themes_json`, `synonyms_json`, `active` |
| `aspect_labels` | Clause-level ABSA labels with product attribution | `feedback_id`, `theme_id`, `polarity`, `quote_text`, `quote_start`, `quote_end`, `sku_id` (nullable FK), `product_ref`, `confidence`, `tier` (`SPACY`/`LLM`) |
| `signal_labels` | Intent, tone, named entities | `feedback_id`, `intent`, `intent_confidence`, `tone`, `entities_json`, `tier` |
| `label_overrides` | Immutable human overrides | `target_table`, `target_id`, `old_value_json`, `new_value_json`, `reviewer_id`, `reason` |
| `routing_rules` | Intent → suggested queue mapping | `intent`, `suggested_queue` |
| `routing_suggestions` | Per-item queue suggestion | `feedback_id`, `intent`, `suggested_queue` |
| `tenant_threshold_configs` | Hybrid gate confidence threshold `tau` | `tau` (default `0.80`) |
| `classification_jobs` | Per-item pipeline execution record | unique `job_key`, `status` (`COMPLETED`/`FAILED`), `tier` (`LOCAL`/`LLM_API`), `pipeline_trace` (JSONB) |
| `model_routing_telemetry` | Latency, confidence, flags, tokens | `job_id`, `tier`, `confidence`, `escalation_flags`, `latency_ms`, `provider`, `model`, `prompt_tokens`, `completion_tokens` |
| `themes` | Strategic themes materialized per taxonomy | `theme_id`, `name`, `taxonomy_ver` |
| `observations` | TF-IDF agglomerative clusters | `obs_id`, `theme_id`, `dataset_type`, `title`, `tfidf_centroid`, `status`, `lookback_days` |
| `observation_members` | Observation membership | `obs_id`, `feedback_id`, `quote_text`, `excluded` |
| `highlights` | Deterministic SQL highlight cards | `theme_id`, `observation_id`, `unique_count`, `sentiment_split`, `period_delta` |
| `observation_aliases` | Merge redirect map | `old_obs_id` → `new_obs_id` |
| `observation_revisions` | Immutable curation history | `obs_id`, `action`, `before_json`, `after_json`, `actor_id`, `reason` |

## Hybrid Storage Boundary

Raw uploaded `.csv` and `.json` files are stored on local disk at `backend/storage/uploads/` and referenced by `feedback_sources.file_path` (alongside `file_name`, `file_size`, and `row_counts`). PostgreSQL never stores uploaded file blobs.
