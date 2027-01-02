# Customer Feedback & Sentiment Intelligence (Modules 13 & 14)

Full-stack Voice-of-Customer ingestion, PII redaction & vault management, conditional translation, and hybrid Local-NLP + LLM Sentiment Intelligence platform.

## Tech Stack

- **Backend:** Python 3.11 + FastAPI + Pydantic v2 + SQLAlchemy + Supabase PostgreSQL (`backend/`)
- **NLP / Privacy:** Presidio + `spaCy` (`en_core_web_sm`) + VADER + `scikit-learn` + `langdetect`
- **LLM Fallback:** Gemini API (`gemini-3.5-flash-lite` default via pluggable provider interface)
- **Voice transcription:** Groq Whisper API (`whisper-large-v3`). Add `GROQ_API_KEY` in `.env` when you have it. Audio is transcribed, then the text is redacted and analyzed.
- **Frontend:** React 19 + TypeScript + Vite (`frontend/`)
- **Hybrid Storage:** Raw uploaded CSV/JSON/audio files stored on local disk (`backend/storage/uploads/`); file metadata, redacted text, translations, encrypted PII vault keys, and Module 14 analytics stored in Supabase PostgreSQL.

## Quick Start

### 1. Python Virtual Environment (`.venv`)

From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe -m spacy download en_core_web_sm
```

### 2. Apply Clean Supabase Schema (Modules 13 & 14 Only)

Run [`backend/migrations/001_modules_13_14_schema.sql`](backend/migrations/001_modules_13_14_schema.sql), [`backend/migrations/002_module_13_5_catalog_qa.sql`](backend/migrations/002_module_13_5_catalog_qa.sql), [`backend/migrations/003_module_13_5_intelligent_resolution.sql`](backend/migrations/003_module_13_5_intelligent_resolution.sql), [`backend/migrations/004_drop_returns_qa.sql`](backend/migrations/004_drop_returns_qa.sql), and [`backend/migrations/005_voice_whisper.sql`](backend/migrations/005_voice_whisper.sql) against your dedicated Supabase PostgreSQL database (all idempotent). Rollback for the drop is [`backend/migrations/004_drop_returns_qa.down.sql`](backend/migrations/004_drop_returns_qa.down.sql). Rollback for voice tables is [`backend/migrations/005_voice_whisper.down.sql`](backend/migrations/005_voice_whisper.down.sql).

### 3. Start the Backend (Port 8013)

```powershell
cd backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8013
```

### 4. Start the Frontend (Port 5173)

```powershell
cd frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5173
```

Open `http://127.0.0.1:5173` and sign in with any Supabase Auth account. All authenticated users have full workspace access (no RBAC restrictions).

## Tests

```powershell
cd backend
..\.venv\Scripts\python.exe -m pytest -v
```

## Documentation Index

- [`docs/README.md`](docs/README.md) — Documentation hub
- [`docs/architecture.md`](docs/architecture.md) — Clean modular architecture, hybrid storage, auth, and pipelines
- [`docs/database.md`](docs/database.md) — Dedicated Modules 13 & 14 Supabase schema
- [`docs/module-13.md`](docs/module-13.md) — Ingestion, deduplication, tuned PII redaction + Vault, `langdetect` English-bypass translation, catalog & competitors
- [`docs/module-13-5-pipeline.md`](docs/module-13-5-pipeline.md) — Complete Module 13.5 multi-brand resolution and isolated competitor benchmark guide
- [`docs/module-14.md`](docs/module-14.md) — Hybrid Local-vs-LLM ABSA, intent/tone/entities, `pipeline_trace`, `COMPLETED` guarantees, themes/observations/curation
- [`docs/api.md`](docs/api.md) — Full HTTP endpoint reference
- [`docs/frontend.md`](docs/frontend.md) — React + Vite pages and UI flows
- [`docs/testing.md`](docs/testing.md) — Automated `pytest` suite and verification steps
- [`docs/progress.md`](docs/progress.md) — Current implementation status
