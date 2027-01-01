# API Reference

Base URL: `http://127.0.0.1:8013` (proxied from Vite via `/api`).
All `/v1/*` routes (except `/v1/public-config`) require `Authorization: Bearer <supabase_access_token>`.
**Zero RBAC:** Every authenticated user has full access to all endpoints below. Unauthenticated requests return `401`.

## Health & Session

| Method | Path | Purpose |
|---|---|---|
| `GET` | `/health` | Service liveness check |
| `GET` | `/v1/health/llm` | Live Gemini API ping and masked key/model diagnostics |
| `GET` | `/v1/public-config` | Public Supabase URL and publishable key |
| `GET` | `/v1/session` | Authenticated user, workspace, and project context |

## Module 13.1 — Ingestion, Local File Storage & Sources

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/feedback/imports` | Ingest direct text (`text`), CSV file (`file`), or JSON file (`file`); saves raw CSV/JSON to `backend/storage/uploads/`, runs PII redaction, `langdetect`, conditional translation, and full Module 14 analysis |
| `GET` | `/v1/feedback/sources` | List sources with `file_name`, `file_size`, `file_path`, `row_counts`, `dataset_type`, and `status` |
| `GET` | `/v1/feedback/sources/{source_id}` | Source detail with local file metadata, redacted items, and row-level `import_errors` |
| `POST` | `/v1/feedback/sources/{source_id}/sync` | Manual sync check for a source |
| `DELETE` | `/v1/feedback/sources/{source_id}` | Revoke/delete source (`?purge_items=true` removes associated items & vault entries) and rebuilds downstream insights cleanly |
| `GET` | `/v1/feedback/items` | List feedback items with `redacted_original`, `translated_text`, `detected_language`, `was_translated`, `analysis_status`, `overall_sentiment`, `overall_confidence`, `analysis_tier`, `labels`, `signals`, and `pipeline_trace` |
| `GET` | `/v1/feedback/import-errors` | List quarantined malformed rows with PII-safe error reasons |

## Module 13.4 — PII Redaction & PII Vault Management

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/privacy/redact-preview` | Preview tuned Presidio + spaCy + regex redaction without persisting |
| `GET` | `/v1/privacy/patterns` | List custom tenant regex PII rules |
| `PUT` | `/v1/privacy/patterns` | Create, update, enable, or disable a custom regex rule (rejects invalid regex with `400`) |
| `DELETE` | `/v1/privacy/patterns/{rule_id}` | Permanently delete a custom regex rule |
| `GET` | `/v1/privacy/vault` | List encrypted PII vault keys (optional `?feedback_id=` filter; masked until revealed) |
| `GET` | `/v1/privacy/vault/{token_id}/reveal` | Decrypt and reveal the original PII value for a single vault token |
| `POST` | `/v1/privacy/vault/reveal` | Decrypt and reveal a vault token by `{ token_id }` payload |
| `DELETE` | `/v1/privacy/vault/{token_id}` | Permanently delete a single vault key (redacted placeholder stays safe in feedback text) |
| `DELETE` | `/v1/privacy/vault/feedback/{feedback_id}` | Permanently delete all vault keys linked to a feedback item |
| `POST` | `/v1/privacy/delete-subject` | Purge vault keys matching a token or feedback subject |

## Module 13.2 — Language Detection & Conditional Translation

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/v1/translation/translate` | Detect language via `langdetect`; strictly bypasses translation for English (`en` → `is_translated=false`, `translated_text=null`); translates non-English PII-redacted text to English |

## Module 13.5 — Multi-Brand Catalog, Intelligent Resolution, Cohorts, Returns, QA Tasks & Isolated Competitors

*(Full request/response examples in [module-13-5-pipeline.md](module-13-5-pipeline.md).)*

| Method | Path | Purpose |
|---|---|---|
| `GET` / `POST` / `PATCH` | `/v1/catalog/categories`, `/v1/catalog/categories/{category_id}` | List, create, or update physical-product and service categories (`offering_type`) |
| `GET` / `POST` / `PATCH` / `DELETE` | `/v1/catalog/skus`, `/v1/catalog/skus/{sku_id}` | List, register, update, reassign category, manage `brand`/`company_name` & `aliases`, or delete SKUs (auto-refreshes local alias matcher) |
| `POST` | `/v1/catalog/links/{link_id}/map` | One-click map an unmapped `raw_product_mention` to an existing or newly created SKU (optionally saving the mention as an alias) |
| `GET` | `/v1/catalog/rollup` | Offering Type → Category → Brand → SKU → Linked Feedbacks rollup with per-SKU aspect-bound sentiment (zero cross-pollution) and `unmapped_mentions` |
| `GET` / `POST` | `/v1/feedback/returns/cohorts` | List or idempotently upsert eligible order cohorts (JSON body or CSV/JSON file saved locally) |
| `POST` | `/v1/feedback/returns/import` | Log manual return or bulk upload owned returns with idempotent `(order_id, sku)` dedup & NLP defect inference |
| `GET` | `/v1/feedback/returns` | List owned returns with `order_id`, `defect_source`, and redacted comments |
| `GET` | `/v1/feedback/returns/summary` | Deterministic owned return rate overall, `by_sku`, `by_brand`, `by_category`, and `by_variant_defect` (`null` / `Unavailable` when `n=0`) |
| `GET` / `POST` / `PATCH` | `/v1/feedback/qa-tasks`, `/v1/feedback/qa-tasks/{task_id}` | Create and track QA tasks with `severity`, verified `return_rate_pct`, linked return/feedback IDs & redacted quotes, and `resolved_at` |
| `POST` | `/v1/feedback/competitors/import` | Import isolated competitor reviews tagged with `competitor_name` (`dataset_type='competitor'`, saved locally) |
| `GET` | `/v1/returns/competitors/compare` | Aligned Owned vs. Competitor comparison (`competitor_name`, `category_id`/`category_name`, `channel`, `start_date`/`end_date`) with separate denominators (`n_owned` vs `n_competitor`), small-sample notes, and `competitor_return_rate=null` |

## Module 14 — Hybrid Sentiment Analysis, Pipeline Trace & Insights

| Method | Path | Purpose |
|---|---|---|
| `GET` / `POST` | `/v1/sentiment/taxonomies` | List or create versioned aspect taxonomy |
| `GET` | `/v1/sentiment/taxonomies/active` | Active taxonomy version |
| `POST` | `/v1/sentiment/taxonomies/{version}/activate` | Activate a taxonomy version |
| `POST` | `/v1/sentiment/classify-batch` | Re-run hybrid sentiment analysis on feedback items |
| `GET` | `/v1/sentiment/items/{feedback_id}/labels` | Aspect labels (with overrides applied), overall sentiment, and `pipeline_trace` |
| `PUT` | `/v1/sentiment/labels/{label_id}/override` | Human override for aspect theme or polarity (immutable audit trail; overrides always win) |
| `GET` / `PATCH` | `/v1/sentiment/items/{feedback_id}/signals` | Read or independently edit entities, intent, tone, and suggested routing queue |
| `GET` | `/v1/sentiment/intents/summary` | Intent counts summary |
| `GET` / `POST` | `/v1/sentiment/routing-rules` | List or upsert intent → suggested queue rules |
| `POST` | `/v1/sentiment/pipeline/run` | Run 14.3 hybrid pipeline across items |
| `GET` | `/v1/sentiment/pipeline/completeness` | Reconciled pipeline counters (`total_items`, `completed_count`, `analyzed_locally_count`, `analyzed_by_llm_count`, `local_percentage`, `llm_percentage`, `failed_count`, `reconciled`) |
| `GET` / `PUT` | `/v1/sentiment/pipeline/threshold` | Read or update confidence threshold `tau` (default `0.80`) |
| `POST` | `/v1/sentiment/pipeline/retry-failed` | Retry any `FAILED` jobs |
| `GET` | `/v1/sentiment/pipeline/jobs/{feedback_id}` | Full `pipeline_trace` drill-down (tier, local NLP output, escalation triggers, LLM output, latencies, tokens) |
| `GET` | `/v1/sentiment/themes` | Unique-comment theme metrics, sentiment split, and prior-window delta |
| `GET` | `/v1/sentiment/themes/{theme_id}` | Theme drill-down to observations and redacted quotes |
| `GET` | `/v1/sentiment/observations` | List active observations (`?dataset_type=owned` or `competitor`) |
| `POST` | `/v1/sentiment/observations/rebuild` | Rebuild TF-IDF agglomerative clusters |
| `GET` | `/v1/sentiment/observations/{obs_id}` | Observation detail (follows merge aliases) |
| `GET` | `/v1/sentiment/observations/{obs_id}/evidence` | Redacted evidence snippets |
| `GET` | `/v1/sentiment/highlights` | Deterministic highlight cards |
| `GET` / `PATCH` | `/v1/observations`, `/v1/observations/{obs_id}` | Curation list, detail, and rename |
| `POST` | `/v1/observations/{obs_id}/link` | Link a feedback item to an observation |
| `POST` | `/v1/observations/merge` | Transactional merge with unique-comment deduplication and alias creation |
| `POST` | `/v1/observations/{obs_id}/exclude-snippet` | Soft-exclude snippet from observation (keeps feedback row intact) |
| `GET` | `/v1/observations/{obs_id}/revisions` | Immutable revision history |
| `POST` | `/v1/observations/{obs_id}/rollback/{rev_id}` | Roll back observation to a prior revision |
| `PUT` | `/v1/observations/{obs_id}/lookback` | Update observation lookback window |
