# Module 14 — Hybrid Sentiment Intelligence, Pipeline Trace & Insights

## Core Guarantee: 100% `COMPLETED` Status (Zero Stuck Items)

Every ingested or re-analyzed feedback item finishes cleanly with `analysis_status = "COMPLETED"` (and `classification_jobs.status = "COMPLETED"`). Items never hang in `pending`/`in_process` or get dumped into `review`/`REVIEW_REQUIRED`:

- **Unicode Normalization & Domain Negation:** `normalize_unicode_text()` converts curly apostrophes/smart quotes/dashes (`’`→`'`, `“`→`"`, `–`→`-`) 1-to-1 before VADER, spaCy, and regex matching so contractions like `doesn’t fit well` and `I’m disappointed` negate properly. Compound `and` clauses with distinct aspects split into separate ABSA labels (`product_quality` + `sizing_fit`), and unmatched sentiment-bearing clauses aggregate into overall sentiment.
- **Tone/Intent Consistency & Confidence Alignment:** Complaint intents (`product_defect`, `refund_request`, `delivery_issue`, etc.) or negative tones (`frustrated`, `angry`) contradicting positive local polarity raise `sentiment_tone_contradiction` (forcing LLM escalation and preventing positive fallback labels). `overall_confidence` (from the finalizing engine) and `local_precheck_confidence` (`C`) are clearly separated in `pipeline_trace`.
- **Calibrated Local NLP Confidence:** Clear single-polarity reviews (e.g., *"Fast delivery and great packaging"*) produce calibrated VADER + intent + aspect alignment confidence `C >= 0.80` and finalize immediately via **`LOCAL`**.
- **Resilient Verbatim Quote Binding:** `bind_quote_resilient()` performs exact match -> case-insensitive match -> whitespace-normalized substring match -> best lexical clause overlap so valid LLM aspect quotes never fail validation into a review queue.
- **Transient LLM Retries & Safe Local Fallback:** Gemini API calls retry with bounded backoff on transient errors. If the LLM provider is unconfigured or errors after retries, the pipeline safely finalizes with local NLP labels and records the fallback reason in `pipeline_trace` while still completing cleanly (`status = "COMPLETED"`). Only an unrecoverable system exception could produce `FAILED`.

## How text is broken into chunks

Sentiment analysis does **not** cut text into a fixed character or token size. `analyze_clauses()` in `backend/app/features/sentiment/local_nlp.py` builds chunks in this order:

1. **Unicode normalize** curly quotes and dashes so offsets stay stable.
2. **Sentence split** with spaCy `en_core_web_sm`.
3. **Contrast split** on `but`, `however`, `although`, `yet`, `except`, `though`, `whereas`, `lekin`, `magar`.
4. **Comma split** when a sentence or contrast part contains `, `.
5. **Optional `and` split** only when both sides map to different taxonomy themes, for example `feels cheap and doesn't fit well`.

Example: `"Fast delivery, but the jacket zipper broke on day one"` becomes two chunks: `"Fast delivery"` and `"the jacket zipper broke on day one"`.

Whisper audio windows (~30 seconds) and Whisper transcript segments are a different layer. After redaction, the full redacted transcript is ingested as one feedback item, then this clause splitter runs. Fixed-size chunks (for example 80 or 160 characters) would often mix opposite opinions in one chunk and weaken aspect labels. The current clause rules match how mixed reviews are written.

## Complete Multi-Label Output (14.1 & 14.2)

For every analyzed feedback item, Module 14 produces and persists:

1. **Overall Sentiment** (`positive`, `negative`, `neutral`, `mixed`) + `overall_confidence` score (`0.0–1.0`).
2. **Aspect-Based Sentiment Labels (ABSA):** Clause-level aspect breakdown (`theme_id`, `polarity`, `confidence`, verbatim `quote_text`, `quote_start`, `quote_end`).
   - Example: *"Fast delivery, but the jacket zipper broke on day one"* → `delivery: positive ("Fast delivery")` + `product_quality: negative ("the jacket zipper broke on day one")`.
3. **Service Contact Intent** (`refund_request`, `delivery_issue`, `product_defect`, `bug_report`, `billing_issue`, `sizing_issue`, `praise`, `general_inquiry`, etc.) + `suggested_queue`.
4. **Emotion / Tone** (`satisfied`, `frustrated`, `angry`, `urgent`, `neutral`, `confused`).
5. **Named Entities** (products, brands, features, SKUs) — PII placeholders (`[EMAIL_1]`, `[PHONE_1]`, etc.) are masked before entity extraction so placeholders never leak into `entities_json`.
6. **Human Overrides:** Any logged-in user can override aspect polarity/theme (`PUT /v1/sentiment/labels/{id}/override`) or edit entities, intent, and tone independently (`PATCH /v1/sentiment/items/{id}/signals`). Overrides write an immutable audit trail and always take precedence on reads and rollups.

## 14.3 Hybrid Local vs. LLM Routing & Full Pipeline Trace

### Confidence Formula

```text
C = 0.50 * P_sentiment_max + 0.30 * P_intent_max + 0.20 * S_aspect_alignment
```

Default threshold: `tau = 0.80` (configurable via `PUT /v1/sentiment/pipeline/threshold`).

### Escalation Triggers (Local → `LLM_API`)

Even if `C >= tau`, an item escalates to Tier 2 `LLM_API` when any of the following triggers fire:

- `low_confidence (<value> < <tau>)`
- `multi_aspect_polarity_conflict` (e.g., mixed positive + negative clauses)
- `contrastive_clause_detected` (`but`, `however`, `although`, `yet`, `lekin`, `magar`)
- `non_english_or_translated`
- `sarcasm_or_negation`
- `high_risk_keywords`
- `low_intent_confidence`
- `unmatched_aspect`

### Structured `pipeline_trace` (Stored & Exposed Per Item)

Every `classification_jobs.pipeline_trace` record and `/v1/feedback/items` / `/v1/sentiment/pipeline/jobs/{feedback_id}` response exposes:

```json
{
  "analysis_tier": "LOCAL | LLM_API",
  "final_status": "COMPLETED",
  "tau": 0.80,
  "local_nlp": {
    "confidence": 0.88,
    "sentiment_score": 0.90,
    "intent_confidence": 0.86,
    "aspect_alignment": 0.88,
    "clauses": ["Fast delivery and great packaging"],
    "overall_sentiment": "positive",
    "aspects": [{"theme_id": "delivery", "polarity": "positive", "quote_text": "Fast delivery and great packaging"}],
    "intent": "praise",
    "tone": "satisfied",
    "entities": [],
    "latency_ms": 14
  },
  "escalated_to_llm": false,
  "escalation_reasons": [],
  "llm_analysis": null
}
```

When escalated (`analysis_tier = "LLM_API"`), `llm_analysis` records `provider`, `model` (e.g., `gemini-3.5-flash-lite`), `overall_sentiment`, `confidence`, `aspects` (with bound verbatim quotes), `intent`, `tone`, `entities`, `latency_ms`, `prompt_tokens`, `completion_tokens`, and `fallback_used`.

### Pipeline Summary Counters

`GET /v1/sentiment/pipeline/completeness` returns exact reconciled counters:

- `total_items`
- `completed_count`
- `analyzed_locally_count` & `local_percentage`
- `analyzed_by_llm_count` & `llm_percentage`
- `failed_count` (expected `0`)
- `reconciled` (`completed_count + failed_count == total_items` and `analyzed_locally_count + analyzed_by_llm_count == completed_count`)

## 14.4 Themes, Observations & Highlights

- Unique-comment theme counts (`COUNT(DISTINCT feedback_id)`), sentiment splits, and equal prior-window deltas (with overrides applied).
- TF-IDF (`ngram_range=(1,3)`) + Agglomerative Clustering rebuilds owned and competitor observations separately without calling external LLM APIs.
- Deterministic highlight cards link themes → observations → redacted verbatim quotes.

## 14.5 Observation Curation

All authenticated users can rename observations, link feedback records, merge observations (transactional deduped union + alias redirect), soft-exclude snippets (original feedback stays intact), inspect revision history, and roll back any revision.
