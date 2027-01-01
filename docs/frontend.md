# Frontend (React + Vite)

The frontend lives in `frontend/`, runs on `http://127.0.0.1:5173`, and proxies `/api` to the FastAPI backend on `http://127.0.0.1:8013`.

## Stack

- React 19 + TypeScript + Vite 7 + `react-router-dom`
- Single typed HTTP client in `frontend/src/lib/api/client.ts`
- Clean, uncluttered UI focused on testing and inspecting every Module 13 & 14 backend capability

## Authentication (No RBAC)

- Simple Supabase email/password login screen (`LoginPage.tsx`) backed by `/v1/public-config` and `/v1/session`.
- All RBAC role guards (`RoleGuard`, `permissions.ts`, viewer/editor/admin restrictions) have been removed.
- Every logged-in user can submit feedback, upload CSV/JSON files, inspect and reveal/delete PII vault keys, inspect local-vs-LLM pipeline traces, override sentiment/intent/tone labels, manage taxonomy, curate observations, and delete/revoke sources.
- On `401 Unauthorized`, the client clears the session and returns to Sign In.

## Route Map

| Route | Page | Core Capabilities |
|---|---|---|
| `/feedback` (default) | **Feedback & Sentiment** | Pipeline summary bar, `Offering Type` / `Brand` / `Category` / `SKU` filters, `dataset_type` & `offering_type` badges, multi-SKU + unmapped product mention chips, expandable `FeedbackDrawer` with per-aspect `product_ref`, inline **Map to SKU** control, full **Pipeline Execution Trace**, and label/signal overrides |
| `/import` | **Ingest Feedback** | 3 clean tabs (**Direct Text**, **Upload CSV**, **Upload JSON**) supporting `Owned` / `Competitor` (+ `Competitor Name`), comma-separated multi-SKU input, `Brand`, and `Category` — displays local disk save confirmation, resolved product links, `offering_type`, and row-level `import_errors` |
| `/privacy` | **PII Vault & Redaction** | Dedicated **PII Vault Keys** table with per-key **Reveal / Hide Original** toggle, **Delete Key** button, and **Purge Feedback Keys** action, plus live Redact Preview and custom regex rules CRUD |
| `/pipeline` | **Pipeline Trace** | Reconciled Local vs LLM split, `tau` threshold editor, run/retry controls, and per-item execution trace inspector |
| `/overview` | **Overview** | Workspace KPIs (`Completed / Total`, `Local NLP`, `LLM API`, `Return rate`), volume chart, top negative themes, observations, highlights, and recent imports |
| `/themes` | **Themes** | Strategic themes table, sentiment splits, period deltas, and quote drill-down |
| `/observations` | **Observations** | Ranked TF-IDF observations, rebuild button, redacted quotes, and inline curation |
| `/highlights` | **Highlights** | Deterministic highlight cards with observation and quote drill-down |
| `/curation` | **Curation** | Rename, merge (with deduped preview count), exclude snippet, and revision rollback |
| `/sources` | **Sources** | Imported sources table displaying local file path/size/row counts, detail modal with imported items & `import_errors`, and Delete/Revoke |
| `/products` | **Products & Catalog** | Offering-type counters, **Unmapped Product Mentions** one-click mapper, **Category → Brand → SKU → Linked Feedbacks** rollup with per-SKU aspect-bound sentiment, plus Physical/Service Category & Multi-Brand SKU/Alias management |
| `/returns` | **Returns & QA Tasks** | 3 sub-tabs: **(1) Returns & Deterministic Rates** (SKU, Brand, Category & Variant/Size/Defect rollups + one-click **Open QA Task**), **(2) Order Cohorts** (manual + CSV/JSON upsert), and **(3) QA Tasks** (severity, verified return rate, linked evidence & resolution timestamps) |
| `/competitors` | **Competitor Benchmark** | Aligned filter bar (`competitor_name`, `category`, `channel`, date window), `n_owned` vs `n_competitor` denominators, small-sample notes, per-rival brand breakdown, and isolated competitor CSV/JSON import |
| `/taxonomy` | **Taxonomy** | Active aspect taxonomy, theme/synonym editor, and version activation |
| `/settings` | **Settings** | Authenticated workspace/project context and quick links |

## Commands

```powershell
cd frontend
npm install
npx tsc --noEmit
npm run build
npm run dev -- --host 127.0.0.1 --port 5173
```
