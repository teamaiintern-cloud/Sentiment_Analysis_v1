# Module 13.5 — Multi-Brand Catalog, Intelligent Product/Service Resolution, Returns & Isolated Competitor Benchmark (`CH-I08`)

This guide documents the complete, production architecture of **Module 13.5** across PostgreSQL (Supabase), FastAPI (`backend/app/features/catalog/` and `backend/app/features/returns/`), Module 14 sentiment integration, and the React + Vite frontend.

---

## 1. End-to-End Architecture

Real-world feedback arrives on a random, mixed basis: pure service complaints (delivery, billing, support), single-product reviews, multi-product reviews spanning multiple items from the same or different brands, verified physical return records, and rival competitor datasets. Module 13.5 classifies and resolves every record deterministically without polluting product analytics or leaking competitor metrics into owned totals.

### Architecture Flow (Mermaid)

```mermaid
flowchart TD
    IN["Random Mixed Ingestion\nDirect Text · CSV · JSON · Returns · Competitor"] --> DISK["Local Disk Archive\nbackend/storage/uploads/ (CSV/JSON only)"]
    IN --> AXIS["3-Axis Classification\ndataset_type (owned|competitor)\nrecord_type (feedback|return)\ncompetitor_name"]
    AXIS --> PII["Module 13.4\nPresidio + spaCy + Regex PII Redaction\n& Encrypted PII Vault"]
    PII --> TRANS["Module 13.2\nlangdetect (seed=0)\nEnglish Bypass / Non-EN Translation"]
    TRANS --> S1["Stage 1: Explicit Multi-SKU Parsing\nproduct_sku / product_skus (conf=1.0)"]
    S1 --> S2["Stage 2: Zero-Cost Local Catalog Matcher\nCached spaCy PhraseMatcher over SKU, name & aliases\n+ Unmapped Product Mention Capture"]
    S2 --> M14["Module 14 Hybrid Sentiment Pipeline\nLocal NLP (spaCy+VADER+sklearn) <-> Confidence Gate (tau=0.80) <-> Gemini LLM"]
    M14 --> S3["Stage 3: LLM Enrichment & Defect Inference\nmentioned_products + per-aspect product_ref\n+ local/LLM inferred_defect_code"]
    S3 --> BIND["Clause-Level Aspect-to-SKU Binding\naspect_labels.sku_id & product_ref\n(Zero cross-product sentiment pollution)"]
    BIND --> S4["Stage 4: Deterministic offering_type\nphysical_product | service | mixed | general_brand"]

    S4 --> ROLLUP["Owned Multi-Brand Catalog Rollup\nOffering -> Category -> Brand -> SKU -> Feedbacks"]
    S4 --> RET["Deterministic Returns & Cohorts Engine\n100.0 * distinct_returned_orders / eligible_orders\nNULL -> Unavailable (never 0%)"]
    RET --> QA["Traceable QA Follow-Up Tasks\nSKU + defect_code + severity + verified rate + redacted quotes"]
    S4 --> COMP["Hard Isolation Wall: dataset_type='competitor'\nAligned Benchmark (n_owned vs n_competitor)\ncompetitor_return_rate = null"]
```

### ASCII Overview

```text
+------------------------------------------------------------------------------+
| INPUTS: Direct Text | CSV/JSON (local disk) | Returns/Cohorts | Competitors  |
+--------------------------------------+---------------------------------------+
                                       v
+------------------------------------------------------------------------------+
| 3-AXIS RECORD TAGGING: dataset_type | record_type | competitor_name          |
+--------------------------------------+---------------------------------------+
                                       v
+-------------------+   +-------------------+   +------------------------------+
| 13.4 PII Redact   |-->| 13.2 langdetect   |-->| Stage 1: Explicit Multi-SKU  |
| & Encrypted Vault |   | EN bypass / Trans |   | Stage 2: Local PhraseMatcher |
+-------------------+   +-------------------+   +--------------+---------------+
                                                               v
+------------------------------------------------------------------------------+
| Module 14 Hybrid Sentiment (Local NLP -> Confidence Gate -> Gemini LLM)      |
|  - Stage 3: Merge LLM mentioned_products, product_ref, inferred_defect_code  |
|  - Bind each aspect_label clause -> its specific sku_id                      |
|  - Stage 4: Classify offering_type (physical_product|service|mixed|brand)    |
+-------+------------------------------+------------------------------+--------+
        | (owned)                      | (owned returns)              | (competitor)
        v                              v                              v
+---------------+           +---------------------+        +-------------------+
| Multi-Brand   |           | Order Cohorts +     |        | Isolated Competitor
| Catalog Rollup|           | Idempotent Returns  |        | Benchmark Engine  |
| Cat>Brand>SKU |           | -> SQL Return Rate  |        | n_owned vs n_comp |
| + Map Unmapped|           | -> QA Follow-Up     |        | rate = null       |
+---------------+           +---------------------+        +-------------------+
```

---

## 2. Three-Axis Record Classification Model

Every row in `feedback_items` carries three orthogonal, explicit dimensions:

| Axis | Column | Allowed Values | Default | Purpose |
|---|---|---|---|---|
| **Ownership** | `dataset_type` | `owned`, `competitor` | `owned` | Hard isolation wall preventing competitor data from entering owned totals, rollups, or return rates |
| **Offering** | `offering_type` | `physical_product`, `service`, `mixed`, `general_brand` | `general_brand` | Separates physical merchandise feedback from service/logistics/support and general brand commentary |
| **Record Kind** | `record_type` | `feedback`, `return` | `feedback` | Distinguishes standard customer feedback from verified physical product return reasons |
| **Rival Brand** | `competitor_name` | Nullable `TEXT` | `NULL` | Identifies rival brand (e.g., `RivalWear`, `AudioMax`) when `dataset_type = 'competitor'` |

---

## 3. Database Schema & Relationships

Defined idempotently across [`001_modules_13_14_schema.sql`](../backend/migrations/001_modules_13_14_schema.sql), [`002_module_13_5_catalog_qa.sql`](../backend/migrations/002_module_13_5_catalog_qa.sql), and [`003_module_13_5_intelligent_resolution.sql`](../backend/migrations/003_module_13_5_intelligent_resolution.sql). All tenant tables are scoped by `(workspace_id, project_id)` with zero RBAC role gates.

```mermaid
erDiagram
    product_categories ||--o{ product_catalog_skus : "categorizes"
    feedback_items ||--o{ feedback_product_links : "links M:N"
    product_catalog_skus ||--o{ feedback_product_links : "referenced by"
    feedback_items ||--o{ aspect_labels : "has clauses"
    product_catalog_skus ||--o{ aspect_labels : "attributed to (sku_id)"
    product_catalog_skus ||--o{ product_order_cohorts : "eligible denominator"
    product_catalog_skus ||--o{ product_returns : "returned SKU"
    product_order_cohorts ||--o{ product_returns : "cohort window"
    feedback_items ||--o{ product_returns : "analyzed return reason"
    product_catalog_skus ||--o{ qa_tasks : "QA follow-up"
```

### Core Table Contracts

1. **`product_categories`**
   - Columns: `id`, `workspace_id`, `project_id`, `name`, `slug`, `offering_type` (`physical_product` | `service`), `description`.
   - Default seeded categories:
     - **Physical Products:** `Outerwear & Jackets`, `Footwear`, `Electronics & Audio`, `Apparel`, `Accessories`, `Home & Living`, `Uncategorized`.
     - **Services:** `Delivery & Logistics`, `Customer Support`, `Billing & Refunds`, `Store & App Experience`.
2. **`product_catalog_skus`**
   - Columns: `id`, `workspace_id`, `project_id`, `sku` (uppercase normalized), `company_name`, `brand`, `product_name`, `category_id` (FK → `product_categories`), `category_name`, `aliases` (`JSONB` array of lowercase strings, e.g., `["aero jacket", "winter jacket", "puffer"]`), `variant`, `size`, `defect_codes`, `active`.
   - Supports multiple brands/companies and multiple SKUs per brand inside one workspace.
3. **`feedback_product_links` (M:N Resolution Source of Truth)**
   - Columns: `id`, `workspace_id`, `project_id`, `feedback_id` (FK → `feedback_items` ON DELETE CASCADE), `sku_id` (nullable FK → `product_catalog_skus` ON DELETE SET NULL), `raw_product_mention` (populated for unmapped mentions), `sku_code`, `match_source` (`explicit_input` | `csv_column` | `local_entity_ruler` | `llm_extracted` | `manual_override`), `confidence` (`0.0–1.0`), `created_at`.
   - **Partial Unique Index:** `feedback_product_links_fb_sku_uidx` on `(feedback_id, sku_id) WHERE sku_id IS NOT NULL` prevents duplicate product links on the same feedback while allowing multiple distinct SKUs or unmapped mentions on one review.
   - **Backwards Compatibility:** `feedback_items.product_sku` and `feedback_items.catalog_sku_id` stay synced to the primary linked SKU so existing queries continue working seamlessly.
4. **`aspect_labels` (Clause-Level Product Attribution)**
   - Extended with nullable `sku_id` (FK → `product_catalog_skus` ON DELETE SET NULL) and `product_ref` (`TEXT`, e.g., `"SKU-NP-JKT01"`).
   - Enables multi-product reviews to bind each clause's polarity exclusively to the product discussed in that clause.
5. **`product_order_cohorts`**
   - Columns: `id`, `workspace_id`, `project_id`, `sku_id` (FK → `product_catalog_skus` ON DELETE CASCADE), `cohort_start` (`DATE`), `cohort_end` (`DATE`), `channel` (default `'all'`), `eligible_orders` (`INT CHECK (eligible_orders >= 0)`).
   - **Unique Constraint:** `(workspace_id, project_id, sku_id, cohort_start, cohort_end, channel)` for idempotent upsert.
6. **`product_returns`**
   - Columns: `id`, `workspace_id`, `project_id`, `catalog_sku_id`, `sku`, `order_id`, `variant`, `size`, `defect_code`, `defect_source` (`explicit` | `inferred_nlp`), `returned_at`, `cohort_id` (FK → `product_order_cohorts`), `eligible_cohort_id` (legacy compatibility), `feedback_id` (FK → `feedback_items`), `comment_redacted`, `dataset_type` (`CHECK (dataset_type = 'owned')`).
   - **Idempotent Deduplication Index:** `product_returns_order_sku_uidx` on `(workspace_id, project_id, order_id, catalog_sku_id) WHERE order_id IS NOT NULL AND catalog_sku_id IS NOT NULL`.
7. **`qa_tasks`**
   - Columns: `id`, `workspace_id`, `project_id`, `catalog_sku_id`, `sku`, `defect_code`, `title`, `description`, `severity` (`low` | `medium` | `high` | `critical`), `status` (`open` | `in_progress` | `resolved`), `return_rate_pct`, `evidence_feedback_ids`, `linked_feedback_ids` (`JSONB`), `linked_return_ids` (`JSONB`), `evidence_quotes` (`JSONB`), `created_at`, `updated_at`, `resolved_at`.

---

## 4. The 4-Stage Intelligent Product & Offering Resolution Pipeline

Implemented cleanly in [`backend/app/features/catalog/resolver.py`](../backend/app/features/catalog/resolver.py).

### Stage 1 — Explicit Field Parsing (`confidence = 1.0`)
- Accepts **single** (`product_sku` / `sku` / `product_id`) AND **multi-SKU** inputs (`product_skus` / `skus` as a JSON array `["SKU-VS-HDP01", "SKU-VS-SPK02"]` or comma/semicolon-separated string `"SKU-VS-HDP01, SKU-VS-SPK02"`) across Direct Text, CSV, and JSON ingestion.
- Normalizes codes uppercase & trimmed. If a submitted SKU does not yet exist in `product_catalog_skus`, it auto-registers cleanly with the provided `product_name`, `brand`/`company_name`, and `category_name` (or infers a default category from keywords).
- Writes links to `feedback_product_links` with `match_source = 'explicit_input'` (direct text) or `'csv_column'` (file import).

### Stage 2 — Zero-Cost Local Catalog Matching (`$0`, `<5 ms`)
- Builds and caches a per-tenant `spaCy PhraseMatcher(attr="LOWER")` hydrated from active `product_catalog_skus` (`sku`, `product_name`, and every entry in `aliases`).
- **Cache Invalidation:** `invalidate_catalog_matcher(workspace_id, project_id)` is invoked automatically whenever any SKU is created, patched, deleted, or mapped via `/v1/catalog/links/{link_id}/map`.
- Matches longest non-overlapping spans on **PII-redacted** text so random unlabelled feedback like *"The Aero Jacket zipper broke on day one, but the Trail Sneakers are super comfortable"* resolves BOTH `SKU-NP-JKT01` (`conf = 0.95`) and `SKU-NP-SNK02` (`conf = 0.95`) automatically with `match_source = 'local_entity_ruler'`.
- **Unmapped Mention Capture:** When text mentions a capitalized product-like phrase not in the catalog (e.g., *"The Solar Backpack strap tore immediately."*), `detect_unmapped_product_mentions()` inserts a `feedback_product_links` row with `sku_id = NULL` and `raw_product_mention = "Solar Backpack"`. Any logged-in user can map it in one click (`POST /v1/catalog/links/{link_id}/map`) to an existing or newly created SKU—optionally saving `"solar backpack"` as an alias so future reviews match automatically!

### Stage 3 — LLM Multi-Product & Defect Enrichment (Zero Extra API Calls)
- When Module 14's Confidence Gate escalates a review to Gemini (`gemini-3.5-flash-lite`), the single Structured Output JSON prompt additionally returns:
  - `offering_type`: optional hint
  - `mentioned_products`: `[{ raw_name, matched_sku, variant, size }]`
  - `inferred_defect_code`: standardized physical defect code
  - Per-aspect `product_ref`: which product/SKU each aspect clause refers to
- `merge_llm_mentioned_products()` reconciles any newly surfaced product against `product_catalog_skus` (linking known SKUs or recording unmapped mentions).
- **Local Deterministic Defect Inference (`infer_defect_code`):** Runs on return reasons and defect text when `defect_code` is omitted (`broken zipper` → `broken_zipper`, `runs small`/`too tight` → `runs_small`, `stitching`/`seam` → `stitching_defect`, `arrived damaged`/`crushed box` → `damaged_in_transit`, `battery died`/`won't turn on` → `defective_hardware`, etc.), tagging `product_returns.defect_source = 'inferred_nlp'`.

### Clause-Level Aspect-to-SKU Binding (`bind_aspects_to_skus`)
For each aspect label on a feedback item:
1. **Service Themes Stay Service-Level:** Themes in `{"delivery", "customer_support", "billing", "app_ux"}` are never bound to a physical SKU (`sku_id = None`, `product_ref = None`).
2. **Product Themes Bind to Exact SKU:**
   - First checks `product_ref` (e.g., returned by Gemini) against linked SKUs, product names, and aliases.
   - Next checks if any linked SKU's `sku`, `product_name`, or `aliases` appears directly inside `aspect.quote_text`.
   - Next resolves by character-span proximity inside the full text when multiple SKUs appear in the same review.
   - If the review links to exactly one SKU, binds single-SKU product aspects directly to that SKU.
3. **Zero Cross-Pollution in Rollups:** `GET /v1/catalog/rollup` computes every SKU's sentiment strictly from `aspect_labels WHERE sku_id = <that_sku>` (falling back to `overall_sentiment` only if no aspect is bound). Thus in *"The Aero Jacket zipper broke on day one, but the Trail Sneakers are super comfortable and delivery was fast"*:
   - `SKU-NP-JKT01` (`Aero Winter Jacket`) records **negative** (`product_quality`).
   - `SKU-NP-SNK02` (`Trail Runner Sneakers`) records **positive** (`sizing_fit` / comfort).
   - Delivery remains a service-level `positive` aspect with `sku_id = None`.

### Stage 4 — Deterministic `offering_type` Truth Table

| Linked Physical Products | Product Aspects Present | Service Aspects Present | Final `offering_type` |
|---|---|---|---|
| `>= 1` | Any | `Yes` (`delivery`, `customer_support`, `billing`, `app_ux`) | **`mixed`** |
| `>= 1` | Any | `No` | **`physical_product`** |
| `0` | `No` | `Yes` (or service intent like `delivery_issue`, `billing_issue`, `refund_request`) | **`service`** |
| `0` | `No` | `No` | **`general_brand`** |

---

## 5. Deterministic Return Rates, Cohort Windows & Idempotent Deduplication

Implemented in [`backend/app/features/returns/service.py`](../backend/app/features/returns/service.py).

- **Formula (100% SQL/Python Deterministic, Never LLM-Computed):**
  $$\text{return\_rate\_pct} = \text{round}\!\left(100.0 \times \frac{\text{distinct\_returned\_orders}}{\text{eligible\_orders}},\; 2\right)$$
- **Zero / Missing Denominator Rule:** If no order cohort exists for a SKU/window OR `eligible_orders == 0`, the API returns:
  - `return_rate: null`, `return_rate_pct: null`
  - `return_rate_status: "Unavailable"`
  - `return_rate_note: "Unavailable — add order cohort"`
  - **Never `0%` or `0.0`** (avoiding misleading false zero-defect rates).
- **Idempotent Return Re-Import:** Uploading or posting returns with `(order_id, sku)` matches `product_returns_order_sku_uidx` and updates the existing row in place (`updated` counter incremented, `0` duplicates created).
- **Return Reason Pipeline:** Every non-empty `return_reason_text` / `comment` creates a `feedback_items` row with `record_type = 'return'`, `dataset_type = 'owned'` and runs through **13.4 PII Redaction → 13.2 `langdetect` Translation → 14 Hybrid Sentiment/ABSA**.
- **Rollup Dimensions:** `GET /v1/feedback/returns/summary` returns overall rate plus deterministic breakdowns `by_sku`, `by_brand`, `by_category`, and `by_variant_defect` (`sku`, `variant`, `size`, `defect_code`, `return_count`, `inferred_count`).
- **One-Click QA Follow-Up Tasks:** `POST /v1/feedback/qa-tasks` automatically captures the SKU's current verified `return_rate_pct`, attaches matching `linked_return_ids`, `linked_feedback_ids`, and redacted `evidence_quotes`, supports `severity` (`low` | `medium` | `high` | `critical`), and tracks status lifecycle `open` → `in_progress` → `resolved` (stamping `resolved_at` automatically upon resolution).

---

## 6. Hard Competitor Isolation & Aligned Benchmarking

- **Write Isolation:** Competitor imports (`POST /v1/feedback/competitors/import` or `POST /v1/feedback/imports` with `dataset_type="competitor"`) stamp `dataset_type = 'competitor'` and `competitor_name` on every item and source. Raw files archive locally in `backend/storage/uploads/`.
- **Query Isolation Wall:** Every owned analytics query (`GET /v1/catalog/rollup`, `GET /v1/feedback/returns/summary`, `GET /v1/sentiment/themes`, `GET /v1/sentiment/observations`) filters strictly on `WHERE dataset_type = 'owned'`. Competitor reviews **never** leak into owned counts, SKU rollups, or return rates.
- **Aligned Comparison (`GET /v1/returns/competitors/compare`):**
  - Filters BOTH datasets identically by `category_id` / `category_name`, `channel`, `start_date` / `end_date` (plus optional `competitor_name` for the rival side).
  - Always returns explicit separate denominators (`n_owned` and `n_competitor`), `small_sample_notes` when `n < 10`, per-rival breakdown (`competitors_by_name`), and `competitor.competitor_return_rate: null` with note `"Private competitor return/sales rates are not measured. Separate denominator n_competitor applies."`.

---

## 7. API Contract Reference & Sample Payloads

All endpoints require `Authorization: Bearer <token>` (zero RBAC — every authenticated user has full access).

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` / `POST` / `PATCH` | `/v1/catalog/categories` | Manage Physical & Service categories |
| `GET` / `POST` / `PATCH` / `DELETE` | `/v1/catalog/skus` | Manage multi-brand SKUs, `company_name`/`brand`, and search `aliases` |
| `POST` | `/v1/catalog/links/{link_id}/map` | One-click map an unmapped `raw_product_mention` to an existing or new SKU (optionally saving alias) |
| `GET` | `/v1/catalog/rollup` | Offering Type → Category → Brand → SKU → Linked Feedbacks rollup + `unmapped_mentions` |
| `GET` / `POST` | `/v1/feedback/returns/cohorts` | List or idempotently upsert eligible order cohorts (JSON, CSV, or JSON file) |
| `POST` | `/v1/feedback/returns/import` | Single or bulk owned returns import with `(order_id, sku)` idempotency & NLP defect inference |
| `GET` | `/v1/feedback/returns/summary` | Deterministic return rates overall, `by_sku`, `by_brand`, `by_category`, `by_variant_defect` |
| `GET` / `POST` / `PATCH` | `/v1/feedback/qa-tasks` | Traceable QA follow-up tasks with severity, verified rate, linked evidence, and `resolved_at` |
| `POST` | `/v1/feedback/competitors/import` | Import isolated competitor reviews tagged with `competitor_name` |
| `GET` | `/v1/returns/competitors/compare` | Aligned Owned vs. Competitor sentiment & theme benchmark with separate denominators |

### Sample 1 — Random Multi-Product Mixed Review (Zero Explicit SKU Provided)

**Request:** `POST /v1/feedback/imports`
```json
{
  "text": "The Aero Jacket zipper broke on day one, but the Trail Sneakers are super comfortable and delivery was fast.",
  "channel": "web"
}
```

**Response Excerpt:**
```json
{
  "accepted": 1,
  "items": [
    {
      "dataset_type": "owned",
      "offering_type": "mixed",
      "record_type": "feedback",
      "analysis_status": "COMPLETED",
      "overall_sentiment": "mixed",
      "product_links": [
        {
          "sku_code": "SKU-NP-JKT01",
          "product_name": "Aero Winter Jacket",
          "brand": "NorthPeak Apparel",
          "category_name": "Outerwear & Jackets",
          "match_source": "local_entity_ruler",
          "confidence": 0.95
        },
        {
          "sku_code": "SKU-NP-SNK02",
          "product_name": "Trail Runner Sneakers",
          "brand": "NorthPeak Apparel",
          "category_name": "Footwear",
          "match_source": "local_entity_ruler",
          "confidence": 0.95
        }
      ]
    }
  ]
}
```

### Sample 2 — One-Click Mapping an Unmapped Product Mention

**Request:** `POST /v1/catalog/links/{link_id}/map`
```json
{
  "new_sku": "SKU-NP-BPK03",
  "product_name": "Solar Backpack",
  "brand": "NorthPeak Apparel",
  "category_name": "Accessories",
  "add_as_alias": true
}
```

### Sample 3 — Order Cohort Upsert & Deterministic Return Rate

**Request:** `POST /v1/feedback/returns/cohorts`
```json
{
  "sku": "SKU-NP-JKT01",
  "cohort_start": "2026-01-01",
  "cohort_end": "2026-12-31",
  "channel": "all",
  "eligible_orders": 400
}
```

**Response (`GET /v1/feedback/returns/summary?sku=SKU-NP-JKT01` after 40 returns):**
```json
{
  "sku": "SKU-NP-JKT01",
  "returned_orders": 40,
  "eligible_orders": 400,
  "n": 400,
  "return_rate": 10.0,
  "return_rate_pct": 10.0,
  "return_rate_status": "ok",
  "formula": "100.0 * distinct_returned_orders / eligible_orders"
}
```

### Sample 4 — Opening a QA Task

**Request:** `POST /v1/feedback/qa-tasks`
```json
{
  "sku": "SKU-NP-JKT01",
  "defect_code": "broken_zipper",
  "severity": "high",
  "title": "Audit Aero Jacket zipper supplier batch",
  "description": "10.0% return rate driven by broken_zipper on Size L"
}
```

### Sample 5 — Aligned Competitor Benchmark

**Request:** `GET /v1/returns/competitors/compare?competitor_name=RivalWear&category_name=Outerwear%20%26%20Jackets`
```json
{
  "n_owned": 2,
  "n_competitor": 2,
  "owned": {
    "feedback_count": 2,
    "return_rate": 10.0,
    "return_rate_status": "ok",
    "sentiment_split": { "positive": 0, "negative": 1, "neutral": 0, "mixed": 1 }
  },
  "competitor": {
    "feedback_count": 2,
    "return_rate": null,
    "competitor_return_rate": null,
    "return_rate_status": "Unavailable",
    "note": "Private competitor return/sales rates are not measured. Separate denominator n_competitor applies."
  },
  "competitors_by_name": [
    { "competitor_name": "RivalWear", "n_competitor": 2, "competitor_return_rate": null }
  ]
}
```

---

## 8. Worked Multi-Brand Test Scenarios & Verification Checklist

Covered automatically in [`backend/tests/test_module_13_5_intelligent.py`](../backend/tests/test_module_13_5_intelligent.py):

| Scenario | Brands / SKUs | Verified Behavior |
|---|---|---|
| **Catalog Setup** | `NorthPeak Apparel` (`SKU-NP-JKT01`, `SKU-NP-SNK02`), `VoltSound Tech` (`SKU-VS-HDP01`, `SKU-VS-SPK02`), `HomeCraft Living` (`SKU-HC-MUG01`) | Multi-brand SKUs & aliases registered; local PhraseMatcher refreshes automatically |
| **A — Pure Service** | None (*"Support agent took 4 days to reply to my billing email."*) | `offering_type = "service"`, `0` SKU links, zero pollution of physical SKU rollups |
| **B — Multi-Product Mixed (No Explicit SKU)** | `NorthPeak Apparel` (*"The Aero Jacket zipper broke on day one, but the Trail Sneakers are super comfortable and delivery was fast."*) | Local matcher resolves BOTH `SKU-NP-JKT01` & `SKU-NP-SNK02`; `offering_type = "mixed"`; negative quality clause binds to `SKU-NP-JKT01`, positive comfort/fit clause binds to `SKU-NP-SNK02`, delivery stays service-level (`sku_id = None`); rollup shows zero sentiment cross-pollution |
| **C — Explicit Multi-SKU CSV/JSON + Text** | `VoltSound Tech` (`SKU-VS-HDP01`, `SKU-VS-SPK02`) | Multi-SKU CSV & JSON files saved locally in `backend/storage/uploads/`; grouped strictly under `Electronics & Audio → VoltSound Tech` separate from `NorthPeak Apparel` |
| **D — Unmapped Mention → One-Click Map** | *"The Solar Backpack strap tore immediately."* → `SKU-NP-BPK03` (`Accessories`) | Captured as `raw_product_mention = "Solar Backpack"` (`sku_id = None`), mapped via `POST /v1/catalog/links/{id}/map`, alias persisted, appears in `Accessories` rollup |
| **E — General Brand** | *"I really love shopping with NorthPeak overall!"* | `offering_type = "general_brand"`, `0` SKU links |
| **F — Cohorts, Idempotent Returns, NLP Defects & QA** | `SKU-NP-JKT01` (40 / 400 = `10.0%`), `SKU-VS-HDP01` (5 / no cohort = `null`/`Unavailable`) | Exact `10.0%` rate; re-importing same 40-row return CSV creates `0` duplicates (`updated = 40`); omitted defect inferred via NLP (`defect_source = "inferred_nlp"`); QA task attaches rate + redacted quotes and transitions `open` → `in_progress` → `resolved` (`resolved_at` set) |
| **G — Isolated Competitor Brands** | `RivalWear` (`Outerwear & Jackets`), `AudioMax` (`Electronics & Audio`) | `0` leakage into owned feedback counts, owned catalog rollups, or owned return rates; aligned compare returns exact `n_owned` vs `n_competitor` and `competitor_return_rate = null` |
