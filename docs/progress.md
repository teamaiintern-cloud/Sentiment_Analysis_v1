# Implementation Progress

Status values: **Done**, **Out of Scope**.

## Environment & Database

| Item | Status | Notes |
|---|---|---|
| Project `.venv` (Python 3.11 + `en_core_web_sm`) | Done | Clean `backend/requirements.txt` frozen from `.venv` |
| Dedicated Modules 13 & 14 Supabase Schema | Done | Idempotent migrations `001`, `002`, and `003_module_13_5_intelligent_resolution.sql` applied; zero teammate module refs |
| Local Disk File Storage (`backend/storage/uploads/`) | Done | Raw CSV/JSON files saved locally; only metadata & redacted text stored in Supabase |
| Zero RBAC / Open Authenticated Workspace | Done | Removed `rbac.py`, `RoleGuard`, `permissions.ts`, role checks, and vault ACLs; all logged-in users have full access |

## Module 13 — Feedback Collection & Privacy

| Feature | Status | Notes |
|---|---|---|
| 13.1 Direct Text, CSV & JSON Ingestion | Done | Validated intake, local disk storage, row-level `import_errors`, clean source delete/revoke |
| Deduplication Policy | Done | Deterministic upsert on `(project_id, source_id, external_id)` for CSV/JSON; unique IDs + transparent duplicate content flagging for manual text |
| 13.4 Tuned PII Redaction | Done | Presidio + spaCy + regex tuned with zero false positives on Karachi/Lahore/Amazon/Apple/Checkout/Jacket; catches names, emails, phones (`+92`/`03xx`), cards, IBAN, CNIC, SSN, IP, street addresses, order/account IDs |
| 13.4 PII Vault View, Reveal & Delete | Done | Full API + UI to list vault keys, reveal/decrypt original value, delete single key, or purge all keys for a feedback item |
| 13.2 `langdetect` & Conditional Translation | Done | Deterministic `langdetect` (`seed=0`) + Roman Urdu/script handling; strict English (`en`) bypass (`is_translated=False`, `translated_text=None`); dual display for non-English |
| 13.5 Multi-Brand Catalog, 4-Stage Resolution & Isolated Competitors | Done | 3-axis classification (`dataset_type`, `offering_type`, `record_type`), M:N `feedback_product_links`, cached local `PhraseMatcher` over SKU aliases, unmapped mention one-click mapping, clause-level `aspect_labels.sku_id` binding, and aligned isolated competitor benchmarking. Returns, order cohorts, and QA tasks were removed. See [module-13-5-pipeline.md](module-13-5-pipeline.md). |
| 13.3 Voice Transcription | Done | Groq Whisper (`whisper-large-v3`) transcribes uploaded audio. Raw transcript stays in memory, then PII redaction, translation, ingest, and Module 14 sentiment run on the redacted text. Requires `GROQ_API_KEY`. |

## Module 14 — Hybrid Sentiment Intelligence

| Feature | Status | Notes |
|---|---|---|
| 14.1–14.2 Multi-Label ABSA, Intent, Tone, Entities | Done | Overall sentiment + clause-level ABSA + resilient verbatim quotes + intent/queue + tone + placeholder-free entities + human overrides |
| 14.3 Hybrid Local vs. LLM Routing & Trace | Done | Calibrated Local NLP (`LOCAL`) + Gemini `gemini-3.5-flash-lite` fallback (`LLM_API`) with full `pipeline_trace` and reconciled counts |
| 100% `COMPLETED` Lifecycle Guarantee | Done | Eliminated stuck `pending`/`in_process`/`review`/`REVIEW_REQUIRED` states via resilient quote binding, retries, and safe local fallback |
| 14.4 Themes, TF-IDF Observations & Highlights | Done | Owned & competitor insights built cleanly with human overrides honored |
| 14.5 Observation Curation | Done | Rename, link, deduped merge + alias, soft-exclude, and rollback |

## Frontend (React + Vite)

| Feature | Status | Notes |
|---|---|---|
| Simple Auth + Full-Access Navigation | Done | Login via Supabase Auth; zero RBAC role gates |
| 3-Tab Ingest Page | Done | Direct Text, Upload CSV, Upload JSON + local save metadata + `import_errors` |
| Feedback & Sentiment Explorer + Trace Drawer | Done | Pipeline stats bar, `LOCAL`/`LLM API` badges, dual original/translated text, full Local-vs-LLM execution trace, inline overrides |
| PII Vault & Redaction Page | Done | Vault table with Reveal/Hide toggle, Delete Key, Purge Feedback Keys, Live Preview, Custom Rules |
| Pipeline, Overview, Themes, Observations, Highlights, Curation, Sources, Returns, Competitors, Taxonomy, Settings | Done | Clean Vite production build (`tsc --noEmit` + `npm run build` pass with 0 errors) |
