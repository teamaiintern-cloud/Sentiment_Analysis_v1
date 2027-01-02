# Sentiment Analysis Documentation (Modules 13 & 14)

This folder is the documentation hub for the Customer Feedback & Sentiment Intelligence application covering Modules 13 and 14.

## Architecture & Status

- [progress.md](progress.md) — current implementation and verification status
- [architecture.md](architecture.md) — feature-modular backend/frontend layout, `.venv`, hybrid storage, auth (no RBAC), providers, and pipelines
- [database.md](database.md) — dedicated Supabase schema for Modules 13 & 14 only

## Modules

- [module-13.md](module-13.md) — 13.1 ingestion & local file storage, deduplication, 13.3 OpenAI Whisper voice transcription, 13.4 tuned PII redaction & Vault view/delete, 13.2 `langdetect` English-bypass translation, 13.5 overview
- [module-13-5-pipeline.md](module-13-5-pipeline.md) — **Module 13.5 Deep-Dive**: 3-axis classification, 4-stage multi-brand product/offering resolution, clause-level aspect-to-SKU binding, and isolated competitor benchmarking
- [module-14.md](module-14.md) — 14.1–14.3 hybrid Local-NLP vs LLM pipeline (`COMPLETED` guarantee & execution trace), 14.4 themes/observations/highlights, 14.5 curation

## Reference

- [api.md](api.md) — HTTP endpoints (all authenticated users have full access)
- [frontend.md](frontend.md) — React + Vite pages and UI flows
- [testing.md](testing.md) — running `pytest` inside `.venv` and live verification

## Reference Specifications

- `Modules_13_to_16_Master_Implementation_Plan.docx`
- `AI_Platform_Modules_13-16_Development_and_API_Plan.docx`

Secrets stay in `.env` and are never committed or copied into documentation.
