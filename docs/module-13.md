# Module 13 — Feedback Ingestion, Deduplication, PII Redaction & Translation

## 13.1 Feedback Ingestion & Hybrid Storage

`POST /v1/feedback/imports` supports three clean input modes:

1. **Direct Text Input:** Submit single feedback text with optional metadata (`source_name`, `product`, `channel`).
2. **CSV File Import:** Upload `.csv`, parse and validate rows, quarantine malformed rows to `import_errors` with row-level, PII-safe reasons. Column names are matched flexibly (`ReviewText`, `review_text`, `Category`, `product_name`, and similar). If a file only has a category, that value is also used as the product name for the review.
3. **JSON File Import:** Upload `.json` (array of objects or wrapped `{ items/records/reviews/data }`), parse and validate rows, quarantine malformed rows to `import_errors`.

### Hybrid Storage Rule (Supabase Free-Tier Optimized)

- **Raw CSV & JSON files** are saved on local disk under `backend/storage/uploads/<timestamp>_<uuid>_<filename>` via `app/features/ingestion/storage.py`.
- **Supabase PostgreSQL** stores only local file metadata (`file_name`, `file_size`, `file_path`, `row_counts`) on `feedback_sources`, alongside redacted feedback text, conditional translations, encrypted vault keys, and Module 14 analytics. No uploaded file blobs are ever stored in Supabase.
- Deleting/revoking a source (`DELETE /v1/feedback/sources/{source_id}`) marks the source revoked (or purges associated items & vault entries when `purge_items=true`) and rebuilds downstream themes/observations so analytics stay consistent.

## Deduplication Audit & Policy

Implemented in `backend/app/features/deduplication/service.py`:

- **Why the old rule caused bugs:** Previously, omitted `external_id` values fell back to deterministic row indices (`row-1`, `row-2`) or hash collisions, which caused separate imports or short identical reviews (e.g., *"Great service"* from two different customers) to overwrite or collide unexpectedly.
- **Current Policy (Per Mode):**
  1. **CSV / JSON Re-Imports WITH `external_id`:** Deterministic **upsert** on `(project_id, source_id, external_id)`. Re-importing the same file updates existing records in place instead of creating duplicates, returning `updated` counts clearly.
  2. **CSV / JSON Imports WITHOUT `external_id`:** Generates a unique batch-scoped ID (`batch-<uuid>-row-<n>`) so identical short reviews from different customers in the same or separate files are **never silently dropped**.
  3. **Direct Text Submissions:** **Never silently blocked or dropped.** Each submission gets a unique `text-<uuid>` ID; if identical redacted text already exists in the project, the record is still accepted and transparently flagged with `is_duplicate_content: true` and `duplicate_of_id` in `metadata_json` and the API response.

## 13.4 Tuned PII Redaction & PII Vault Management

Implemented in `backend/app/features/pii_redaction/`:

### Precision Fixes (Eliminating False Positives)

- Removed the old naive capitalized-word regex (`_fallback_person_spans`) that falsely redacted brands, products, and sentence words as `[PERSON_N]`.
- Disabled generic NER `LOCATION` redaction so city/country mentions in customer reviews (e.g., *"shipping to Karachi"*, *"arrived in Lahore"*) are preserved for analytics. Street addresses are detected strictly via explicit street/postal address patterns (`ADDRESS`).
- Added `NON_PII_ALLOWLIST` covering common commerce/product/city terms (`Amazon`, `Apple`, `Karachi`, `Lahore`, `Checkout`, `Jacket`, `Shoes`, `Delivery`, etc.) plus spaCy entity-type cross-checks.
- Applied strict per-entity thresholds (`PERSON >= 0.80` with contextual cues like *"My name is..."*, *"from Ali"*, *"contact..."*, or multi-word person names).
- High-precision detection for genuine PII: `PERSON`, `EMAIL`, `PHONE` (international + Pakistan `+92` / `03xx-xxxxxxx`), `CARD` (Luhn-validated, rejecting CNIC/build numbers), `IBAN` (mod-97 validated), `CNIC` (`xxxxx-xxxxxxx-x`, priority 98 > `CARD`), `SSN`, `IP_ADDRESS`, `ADDRESS`, `ORDER_ID` / `ACCOUNT_ID` / `TICKET_ID` (`INV_...`, `ACCT-...`, `TCK-...`), plus custom tenant `pii_rules`.
- Second-scan verification confirms zero residual raw PII before saving to PostgreSQL, FTS, logs, or sending to external LLM APIs.

### PII Vault — Full Human View & Delete

- Every redacted entity mapping (`token_id`, `placeholder`, `entity_type`, `feedback_id`, Fernet-encrypted `ciphertext`, `created_at`) is persisted in `pii_vault_encrypted`.
- Any logged-in user can:
  - **List vault keys:** `GET /v1/privacy/vault` (optional `?feedback_id=`)
  - **Reveal / decrypt original value:** `GET /v1/privacy/vault/{token_id}/reveal` or `POST /v1/privacy/vault/reveal`
  - **Delete a single key:** `DELETE /v1/privacy/vault/{token_id}`
  - **Purge all keys for a feedback item:** `DELETE /v1/privacy/vault/feedback/{feedback_id}`
  - Deleting vault keys permanently removes raw encrypted mappings from Supabase while keeping the safe `[ENTITY_N]` placeholder intact in `feedback_items.redacted_original`.

## 13.2 Language Detection & Conditional Translation

Implemented in `backend/app/features/translation/`:

- **Deterministic `langdetect`:** Uses `langdetect` seeded with `DetectorFactory.seed = 0`, combined with script detection (Urdu/Arabic/Devanagari/CJK/Cyrillic), Roman Urdu vocabulary detection (`ur-latn`), and short-ASCII English stabilization so short English reviews like `"Great service"` or `"Fast delivery"` reliably resolve to `"en"`.
- **Strict English Bypass Rule:** When `detected_language == "en"`, the translation provider is **NEVER called**. The service returns `is_translated = False`, `translated_text = None`, and writes **no** redundant row to `feedback_translations`.
- **Non-English Translation:** When `detected_language != "en"` (e.g., Urdu, Roman Urdu, Spanish, French, German, Arabic), the **PII-redacted text** is translated to English while preserving `[PLACEHOLDER_N]` tokens verbatim. Both `original_text` (PII-redacted) and `translated_text` are stored and returned for side-by-side / stacked UI display.

## 13.5 Multi-Brand Catalog, Intelligent Resolution & Isolated Competitors

*(See the full technical deep-dive in [module-13-5-pipeline.md](module-13-5-pipeline.md).)*

- **3-Axis Record Model:** Every feedback item carries independent `dataset_type` (`owned` | `competitor`), `offering_type` (`physical_product` | `service` | `mixed` | `general_brand`), `record_type` (defaults to `feedback`), and optional `competitor_name`.
- **Multi-Brand Catalog & 4-Stage Intelligent Resolver (`features/catalog/resolver.py`):**
  - Seeded with Physical Product and Service categories (`product_categories.offering_type`) and multi-brand SKUs with searchable `aliases` (`product_catalog_skus`).
  - Stage 1 parses explicit single & multi-SKU fields (`product_sku` / `product_skus`).
  - Stage 2 matches catalog SKUs, product names, and aliases automatically in raw text using a cached zero-cost `spaCy PhraseMatcher` (plus captures unknown product mentions as unmapped `feedback_product_links` rows for one-click mapping via `POST /v1/catalog/links/{link_id}/map`).
  - Stage 3 enriches multi-product attribution & defect inference during escalated Gemini calls (zero extra API calls) and binds each aspect clause to its specific `aspect_labels.sku_id` so multi-product reviews never cross-pollute per-SKU sentiment.
  - Stage 4 deterministically classifies `offering_type`.
- **Isolated Competitor Benchmark (`dataset_type = 'competitor'`):** Hard isolation wall keeps rival reviews (`RivalWear`, `AudioMax`, etc.) strictly out of owned totals and rollups. `GET /v1/feedback/competitors/compare` supports aligned window, category, channel, and `competitor_name` filters with separate denominators (`n_owned` vs `n_competitor`) and small-sample notes. Returns & QA (order cohorts, return imports, QA tasks) have been removed.

## 13.3 Voice Transcription (OpenAI Whisper)

`POST /v1/voice/recordings` accepts an audio file plus consent/permission flags.

1. Save the audio on local disk under `backend/storage/uploads/`.
2. Send the file to Groq Whisper (`whisper-large-v3`) using `GROQ_API_KEY`.
3. Keep the raw transcript in memory only.
4. Redact PII on each Whisper segment and on the full transcript.
5. Translate non-English redacted text.
6. Ingest the redacted transcript as owned feedback and run Module 14 sentiment analysis.

If `GROQ_API_KEY` is missing, the API returns `503` with a clear missing-key message. Whisper's own ~30 second audio windows are separate from the later text clause chunks used by sentiment analysis.
