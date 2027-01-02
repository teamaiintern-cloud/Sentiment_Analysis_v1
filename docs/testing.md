# Testing & Verification

## Prerequisites

Ensure the project `.venv` is installed with `en_core_web_sm` and `.env` points to your dedicated Supabase database (and optional `GEMINI_API_KEY` for live LLM tests). Voice tests mock Whisper, so `GROQ_API_KEY` is not required for the automated suite.

## Automated Backend Suite (`pytest` inside `.venv`)

Run all automated tests:

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest -v
```

Run only offline/mocked tests (without live Gemini network calls):

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest -v --ignore=tests/test_gemini_live.py
```

Run the live Gemini smoke test (`gemini-3.5-flash-lite`):

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest -v tests/test_gemini_live.py -m live_gemini
```

## Frontend Type-Check & Build

```powershell
cd frontend
npx tsc --noEmit
npm run build
```

## Test Coverage Map

| Test File | Scope Verified |
|---|---|
| `tests/test_ingestion.py` | Direct text, CSV (valid + malformed rows → `import_errors`), JSON file upload, local disk file persistence in `backend/storage/uploads/`, metadata in Supabase, `(source_id, external_id)` upsert deduplication, transparent manual duplicate flagging, source deletion/revocation |
| `tests/test_pii.py`, `test_pii_cases.py`, `test_pii_patterns.py` | True PII redaction (`PERSON`, `EMAIL`, `PHONE` incl. `+92`/`03xx`, `CARD`, `IBAN`, `CNIC`, `SSN`, `IP_ADDRESS`, `ADDRESS`, `ORDER_ID`/`ACCOUNT_ID`/`TICKET_ID`), zero false positives on locations/brands/products (`Karachi`, `Lahore`, `Amazon`, `Apple`, `Checkout`, `Jacket`), double-scan verification, PII Vault list/reveal/decrypt/delete single key/purge feedback keys, custom regex patterns |
| `tests/test_translation.py` | Deterministic `langdetect` (`seed=0`), strict English bypass (`en` never invokes translator, `is_translated=False`, `translated_text=None`), non-English translation returning both redacted original & English translation with placeholders preserved |
| `tests/test_sentiment.py` | Multi-label ABSA (overall sentiment, aspect polarity, resilient verbatim quotes), intent, tone, placeholder-free entities, human overrides persisting over reclassification |
| `tests/test_pipeline.py` | Simple single-polarity text completing `COMPLETED` via `LOCAL`; mixed/contrastive text (*"Fast delivery, but the jacket zipper broke on day one"*) escalating and completing `COMPLETED` via `LLM_API` with full `pipeline_trace`; safe local fallback on LLM failure/missing key; zero items stuck in `pending`/`in_process`/`review`; exact reconciled completeness counters |
| `tests/test_auth_no_rbac.py` | Authenticated users have full access across all endpoints with zero `403` RBAC blocks; unauthenticated requests return `401` |
| `tests/test_voice.py` | Whisper upload (mocked), consent gate, PII redaction of transcripts, missing `GROQ_API_KEY` (`503`), failed transcription stays `FAILED`, and ingested voice text is sentiment-analyzed |
| `tests/test_competitors.py` | Isolated competitor import/compare, owned totals stay competitor-free, and removed Returns/QA routes return `404` |
| `tests/test_catalog_and_13_5.py` | Product catalog SKU/category rollup, live category reassignment, and competitor isolation against owned catalog totals |
| `tests/test_module_13_5_intelligent.py` | Multi-brand catalog resolution scenarios A–E and isolated competitor compare (scenario G) |
| `tests/test_observations.py` | Theme unique counts, prior-window delta, TF-IDF clustering, highlights, rename, deduped merge + alias redirect, soft-exclude, rollback |
| `tests/test_providers.py`, `test_gemini_live.py` | Provider abstraction and live Gemini `gemini-3.5-flash-lite` integration |
