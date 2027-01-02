# Backend — Customer Feedback & Sentiment Intelligence (Modules 13 & 14)

FastAPI + Pydantic v2 + SQLAlchemy + Supabase PostgreSQL backend for Module 13 (Ingestion, Deduplication, Tuned PII Redaction & Vault, `langdetect` Conditional Translation, Product Catalog & Isolated Competitors) and Module 14 (Hybrid Local-NLP + LLM ABSA, Signals, Pipeline Trace, Themes, Observations & Curation).

## Setup (`.venv`)

From the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m spacy download en_core_web_sm
```

## Environment Variables (`.env`)

- `DATABASE_URL` — Supabase PostgreSQL connection string
- `NEXT_PUBLIC_SUPABASE_URL` — Supabase project URL
- `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` — Supabase anon/publishable key
- `SUPABASE_SECRET_KEY` — Supabase service role key
- `GEMINI_API_KEY` — Gemini API key for conditional translation & Tier 2 LLM escalation
- `GEMINI_MODEL` — default `gemini-3.5-flash-lite`
- `TRANSLATION_PROVIDER` — `gemini` (only invoked for non-English text)
- `LLM_PROVIDER` — `gemini` (or `openai` when configured)
- `TRANSCRIPTION_PROVIDER` — `groq` (default). `openai` and `gemini` remain available as fallback transcribers.
- `GROQ_API_KEY` — Groq API key for Whisper transcription. `groq_api_key` is also accepted. Leave unset until you have the key; uploads then return a clear missing-key error.
- `WHISPER_MODEL` — default `whisper-large-v3`
- `PII_VAULT_KEY` — optional Fernet encryption key for `pii_vault_encrypted`

## Local Upload Storage

Uploaded `.csv`, `.json`, and audio files are written to `backend/storage/uploads/<timestamp>_<uuid>_<filename>`. Only file metadata and redacted/analyzed records are stored in Supabase PostgreSQL. Raw Whisper transcripts are not persisted.

## Run Server

```powershell
cd backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8013
```

## Run Tests

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest -v
```
