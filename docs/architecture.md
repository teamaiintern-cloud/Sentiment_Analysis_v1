# Architecture

## Tech Stack

- **Backend:** Python 3.11 + FastAPI + Pydantic v2 + SQLAlchemy + Supabase PostgreSQL
- **Frontend:** React 19 + TypeScript + Vite
- **NLP / Privacy:** Microsoft Presidio + `spaCy` (`en_core_web_sm`) + VADER + `scikit-learn` + `langdetect`
- **External LLM (Conditional Fallback Only):** Gemini API (`gemini-3.5-flash-lite` default via `backend/app/providers/`)
- **No heavy self-hosted neural models** (no NLLB, no local Whisper, no local LLMs) and **no Next.js**. Speech-to-text uses the OpenAI Whisper API.

## Modular Repository Layout

```text
.venv/                          # Project-level Python 3.11 virtual environment
backend/
├── app/
│   ├── main.py                 # FastAPI entrypoint mounting feature routers
│   ├── core/                   # config.py, db.py, auth.py (no RBAC), health.py
│   ├── models/                 # SQLAlchemy ORM models (__init__.py) & Pydantic v2 schemas (schemas.py)
│   ├── providers/              # Pluggable LLM & translation interfaces (gemini/, openai/ stub)
│   └── features/
│       ├── ingestion/          # 13.1 direct text, CSV, JSON intake, local disk storage, sources, import_errors
│       ├── deduplication/      # Deterministic upsert + transparent manual duplicate detection
│       ├── catalog/            # 13.5 4-stage product & offering resolver (explicit multi-SKU, PhraseMatcher, LLM bind, offering_type)
│       ├── pii_redaction/      # 13.4 tuned Presidio+spaCy+regex engine & PII Vault view/reveal/delete
│       ├── translation/        # 13.2 deterministic langdetect + strict English-bypass translation
│       ├── voice/              # 13.3 Whisper upload, redaction, ingest, sentiment handoff
│       ├── sentiment/          # 14.1-14.3 ABSA, clause splitter, local NLP, confidence gate, LLM fallback, trace
│       ├── insights/           # 14.4-14.5 themes, TF-IDF observations, highlights, curation
│       ├── catalog/            # 13.5 multi-brand catalog, SKU aliases, product resolution
│       └── competitors/        # 13.5 isolated competitor import and comparison
├── storage/
│   └── uploads/                # Local disk storage for uploaded raw CSV & JSON files
├── migrations/                 # Clean idempotent Modules 13 & 14 Supabase migrations (001–004)
├── tests/                      # Feature-organized pytest suite
└── requirements.txt            # Frozen .venv dependencies
frontend/
└── src/
    ├── lib/                    # Typed API client, Supabase auth context, shared filters
    ├── components/             # Chips, FilterBar, FeedbackDrawer, Charts, ConfirmDialog
    ├── layouts/                # AppShell sidebar + topbar
    └── features/               # auth, overview, sources, feedback, pipeline, insights, curation, products, competitors, settings
```

The FastAPI server listens on `127.0.0.1:8013`. Vite runs on `127.0.0.1:5173` and proxies `/api` to `127.0.0.1:8013`.

## Authentication (Zero RBAC)

- Every API request validates a Supabase Bearer JWT via `backend/app/core/auth.py` and auto-provisions the user's `users`, `workspaces`, and `projects` records if missing.
- **All RBAC restrictions are removed:** there are no `viewer`/`editor`/`admin`/`compliance` role gates, no role-based `403` blocks, and no vault ACL restrictions.
- Every logged-in user has full access to ingest feedback, analyze items, override labels, view/reveal/delete PII vault keys, curate observations, manage taxonomy, and delete/revoke sources.

## Hybrid Storage Architecture (Supabase Free-Tier Safe)

- **Local Disk (`backend/storage/uploads/`):** All uploaded raw `.csv` and `.json` files are saved locally under `backend/storage/uploads/<timestamp>_<uuid>_<filename>`. Raw file blobs are never stored in Supabase PostgreSQL or Supabase Storage.
- **Supabase PostgreSQL:** Stores file metadata (`file_name`, `file_size`, `file_path`, `row_counts`) on `feedback_sources`, along with redacted feedback text, conditional translations, encrypted PII vault mappings, sentiment labels, and structured `pipeline_trace` telemetry.

## Providers

Translation and Module 14.3 LLM escalation sit behind interfaces in `backend/app/providers/`:

| Concern | Env var | Default |
|---|---|---|
| Translation (non-English only) | `TRANSLATION_PROVIDER` | `gemini` |
| 14.3 LLM escalation | `LLM_PROVIDER` | `gemini` |
| Gemini model | `GEMINI_MODEL` | `gemini-2.5-flash` (overridable via `.env`) |

`.env` is resolved deterministically via `Path(__file__).resolve()` with `load_dotenv(override=True)`, stripping whitespace/quotes and passing `api_key` explicitly into a cached singleton `genai.Client` (avoiding `GOOGLE_API_KEY` conflicts). Startup `lifespan` pre-warms `spaCy`, `Presidio`, `VADER`, `scikit-learn`, and `GeminiClient` once. Live Gemini status is verified via `GET /v1/health/llm`.

Transient Gemini API errors (`429`, `5xx`, timeouts) retry with backoff; deterministic auth errors (`401`/`403`) fail fast without stalling requests, record the configured `model` name and explicit `llm_error` in `pipeline_trace`, and fall back cleanly to calibrated local NLP so **every item finishes with `status = "COMPLETED"`**.

## End-to-End Pipeline

1. **Ingest (`features/ingestion/` + `features/deduplication/` + `features/voice/`):** Direct text, CSV upload (saved locally), JSON upload (saved locally), or audio upload transcribed by OpenAI Whisper. Malformed rows quarantine to `import_errors`. Voice transcripts are redacted before they enter this same ingest path.
2. **PII Redaction (`features/pii_redaction/`):** Tuned Presidio + spaCy + regex engine redacts true PII (`PERSON` with strict thresholds/context, `EMAIL`, `PHONE` incl. `+92`/`03xx`, `CARD`, `IBAN`, `CNIC`, `SSN`, `IP_ADDRESS`, `ADDRESS`, `ORDER_ID`/`ACCOUNT_ID`/`TICKET_ID`, custom `pii_rules`), preserves locations/brands/products, encrypts originals into `pii_vault_encrypted`, and verifies zero residual PII on a second pass.
3. **Language Detection & Conditional Translation (`features/translation/`):** Deterministic `langdetect` (`DetectorFactory.seed = 0`) + script/Roman Urdu heuristics. If `detected_language == "en"`, translation is **strictly bypassed** (`is_translated = False`, `translated_text = None`). Non-English redacted text is translated to English and stored alongside `redacted_original`.
4. **Hybrid Sentiment Analysis (`features/sentiment/`):**
   - **Tier 1 (Local NLP):** Clause split + spaCy Matcher + VADER + `scikit-learn` intent classifier computes confidence `C` and escalation flags.
   - **Confidence Gate:** Simple, high-confidence (`C >= tau`, default `0.80`) items with no escalation flags finalize immediately as **`LOCAL`** (`analysis_status = "COMPLETED"`).
   - **Tier 2 (LLM API Escalation):** Mixed-polarity, contrastive, low-confidence, translated/non-English, sarcasm/negation, high-risk, or unmatched-aspect items escalate to `LLM_API`, bind verbatim evidence quotes resiliently, and finalize as **`LLM_API`** (`analysis_status = "COMPLETED"`).
   - Every item stores a structured **`pipeline_trace`** documenting local scores/labels/latency, exact escalation triggers, LLM output/model/latency/tokens, and final status.
5. **Intelligent Product/Offering Resolution & Isolated Competitors (`features/catalog/` + `features/competitors/`):** 3-axis tagging (`dataset_type`, `offering_type`, `record_type`), 4-stage multi-brand product resolution (explicit multi-SKU, cached `spaCy PhraseMatcher` over SKU aliases, LLM enrichment + unmapped mention capture, clause-level aspect-to-SKU binding), and isolated competitor benchmarking. See [module-13-5-pipeline.md](module-13-5-pipeline.md).
6. **Insights & Curation (`features/insights/`):** Owned and competitor datasets compute separate theme metrics, TF-IDF observations, deterministic highlight cards, and full revisioned curation (rename, link, merge, exclude, rollback).

## Out of Scope

- Modules 15 (Surveys) and 16 (Assistant / Action Center).
