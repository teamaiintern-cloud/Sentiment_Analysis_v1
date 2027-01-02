"""Tier 1 Classical Local NLP: spaCy + VADER + scikit-learn ABSA, Intent, Tone, Entities.

Zero external LLM calls. Produces calibrated local confidence, clause splits,
verified verbatim evidence quotes, overall sentiment, and placeholder-clean entities.
"""

from __future__ import annotations

import re
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session
from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from app.features.pii_redaction.engine import PLACEHOLDER_RE
from app.features.sentiment.clause_split import PRODUCT_PATTERNS, get_nlp, normalize_unicode_text, split_clauses
from app.features.sentiment.intent_model import predict_intent
from app.features.sentiment.overrides import apply_aspect_override, apply_signal_override, latest_override
from app.features.sentiment.taxonomy import DEFAULT_ROUTING, ensure_default_routing, get_active_taxonomy
from app.models import AspectLabel, FeedbackItem, FeedbackTranslation, RoutingRule, RoutingSuggestion, SignalLabel

LOCAL_MODEL_VER = "spacy-vader-sklearn-v2"
SKU_RE = re.compile(r"\b[A-Z]{2,}[-_]\d{1,6}\b")
PRODUCTS = set(PRODUCT_PATTERNS)
BRANDS = {
    "amazon", "apple", "google", "samsung", "nike", "adidas", "sony", "dell",
    "shopify", "daraz", "zara", "uniqlo", "ikea", "fedex", "dhl", "tcs",
}

_ANALYZER = SentimentIntensityAnalyzer()
_ANALYZER.lexicon.update(
    {
        "fast": 2.0,
        "quick": 1.8,
        "quickly": 1.8,
        "smooth": 1.8,
        "helpful": 1.8,
        "great": 2.8,
        "excellent": 3.0,
        "awesome": 3.0,
        "perfect": 3.0,
        "love": 2.8,
        "loved": 2.8,
        "slow": -1.8,
        "late": -2.0,
        "delay": -2.0,
        "delayed": -2.0,
        "failed": -2.4,
        "faulty": -2.4,
        "broke": -2.6,
        "broken": -2.6,
        "cheap": -2.0,
        "cheaply": -2.2,
        "disappointed": -2.5,
        "disappointing": -2.5,
        "defective": -2.6,
        "poor": -2.2,
        "unacceptable": -2.8,
        "scam": -3.2,
        "terrible": -3.0,
        "horrible": -3.0,
        "worst": -3.0,
        "damaged": -2.4,
        "missing": -1.8,
        "missed": -2.0,
        "rude": -2.2,
        "tight": -1.2,
        "loose": -1.2,
        "okay": 1.1,
        "fine": 0.9,
        "happy": 2.4,
        "amazing": 3.0,
        "recommend": 1.6,
        "crashed": -2.4,
        "crash": -2.2,
        "rude": -2.2,
        "awful": -2.8,
        "hate": -2.6,
        "loved": 2.8,
    }
)

# Domain e-commerce / CX strong negative phrases & negated positive constructions
NEGATIVE_DOMAIN_PHRASE_RE = re.compile(
    r"\b("
    r"feels?\s+cheap|felt\s+cheap|looks?\s+cheap|cheaply\s+made|"
    r"poor\s+quality|low\s+quality|bad\s+quality|terrible\s+quality|"
    r"runs?\s+(?:too\s+)?(?:small|large|tight|loose)|too\s+(?:small|large|tight|loose)|"
    r"fell\s+apart|falling\s+apart|came\s+apart|ripped|torn|stained|scratched|dented|"
    r"defective|faulty|unacceptable|scam|rip[\s\-]?off|waste\s+of\s+money|"
    r"never\s+arrived|not\s+arrived|still\s+waiting|missing\s+item|wrong\s+(?:item|size|color|order)|"
    r"disappointed|disappointing|dissatisfied|regret\s+buying|"
    r"never\s+buying|would\s+not\s+recommend|won't\s+recommend|not\s+recommend|"
    r"need\s+(?:my\s+)?refund|want\s+(?:a\s+)?refund|app\s+crashed|crashed\s+during|"
    r"not\s+cooling|isn't\s+cooling|not\s+working|isn't\s+working|"
    r"without\s+a\s+working|huge\s+dent|dented"
    r")\b",
    re.IGNORECASE,
)

NEGATED_POSITIVE_RE = re.compile(
    r"\b(?:doesn't|don't|didn't|won't|wouldn't|can't|cannot|couldn't|isn't|aren't|wasn't|weren't|not|never|no|hardly|barely)"
    r"\s+(?:\w+\s+){0,2}"
    r"(?:fit|fits|work|works|working|last|lasts|help|helpful|recommend|worth|good|great|well|properly|right|comfortable|durable|accurate|match|arrive|arrived)\b",
    re.IGNORECASE,
)

INTENT_RULES = [
    ("refund_request", [r"\bneed (?:my )?refund\b", r"\bwant (?:a |my )?refund\b", r"\brefund me\b", r"\bmoney back\b", r"\breturn my\b", r"\bwant a return\b", r"\bplease refund\b"]),
    ("billing_issue", [r"\bcharged\b", r"\bovercharged\b", r"\bbilling\b", r"\binvoice\b", r"\bpayment\b"]),
    ("delivery_issue", [r"\blate\b", r"\bdelay", r"\bnot arrived\b", r"\bnever arrived\b", r"\bstill waiting\b", r"\bmissing package\b"]),
    ("product_defect", [r"\bbroke\b", r"\bbroken\b", r"\bfailed\b", r"\bfaulty\b", r"\bdefect", r"\bdamaged\b", r"\bfeels cheap\b", r"\bwaste of money\b", r"\bnot recommend\b"]),
    ("bug_report", [r"\bbug\b", r"\bcrash", r"\bfreeze", r"\blogin error\b", r"\bcheckout failed\b"]),
    ("feature_request", [r"\bfeature\b", r"\bplease add\b", r"\bwish\b", r"\bwould love if\b"]),
    ("praise", [r"\blove\b", r"\bloved\b", r"\bgreat\b", r"\bexcellent\b", r"\bawesome\b", r"\bperfect\b", r"\bthanks\b", r"\bthank you\b", r"\bfast delivery\b", r"\bsmooth\b", r"\bhappy\b", r"\bamazing\b", r"\bhelpful\b", r"\brecommend\b"]),
]

TONE_RULES = [
    ("urgent", [r"\basap\b", r"\burgent\b", r"\bimmediately\b", r"\bright now\b", r"\bemergency\b"]),
    ("angry", [r"\bangry\b", r"\bfurious\b", r"\bunacceptable\b", r"\bworst\b", r"\bscam\b", r"\blawsuit\b", r"\brude\b"]),
    ("frustrated", [r"\bfailed\b", r"\bterrible\b", r"\bneed my\b", r"\bbroke\b", r"\bbroken\b", r"\bneed (?:my )?refund\b", r"\blate\b", r"\bdelay", r"\bcheap\b", r"\bdisappointed\b", r"\bdisappointing\b", r"\bdoesn't fit\b", r"\bpoor quality\b", r"\bcrash", r"\bdamaged\b", r"\bwaste of money\b"]),
    ("confused", [r"\bconfused\b", r"\bdon't understand\b", r"\bnot sure\b", r"\bunclear\b"]),
    ("satisfied", [r"\bthanks\b", r"\bthank you\b", r"\bgreat\b", r"\blove\b", r"\bloved\b", r"\bhappy\b", r"\bfast\b", r"\bsmooth\b", r"\bexcellent\b", r"\bperfect\b", r"\bamazing\b", r"\bhelpful\b", r"\bquickly\b"]),
]

RESOLVED_REFUND_RE = re.compile(
    r"\brefund\b.{0,40}\b(processed|issued|received|completed|approved|quickly)\b|"
    r"\b(processed|issued|received|completed|approved)\b.{0,40}\brefund\b",
    re.IGNORECASE,
)
GENERIC_REVIEW_RE = re.compile(
    r"\b(happy|terrible|amazing|awful|recommend|purchase|experience|overall|love|hate|disappointed|pretty good|not good)\b",
    re.IGNORECASE,
)
TONE_PRIORITY = {"angry": 5, "urgent": 4, "frustrated": 3, "confused": 2, "satisfied": 1, "neutral": 0}
INTENT_PRIORITY = {
    "refund_request": 8,
    "billing_issue": 7,
    "delivery_issue": 6,
    "product_defect": 5,
    "bug_report": 4,
    "feature_request": 3,
    "praise": 2,
    "general_inquiry": 1,
}

KEEP_ENTITY_LABELS = {"PRODUCT", "SKU", "ORG", "BRAND", "FEATURE"}


def classification_text(db: Session, item: FeedbackItem) -> str:
    translation = db.scalar(
        select(FeedbackTranslation).where(
            FeedbackTranslation.workspace_id == item.workspace_id,
            FeedbackTranslation.feedback_id == item.id,
            FeedbackTranslation.target_lang == "en",
        )
    )
    if translation and translation.translated_text and item.lang != "en":
        return translation.translated_text
    return item.redacted_original


def _theme_terms(theme: dict, synonyms_json: dict) -> list[str]:
    terms = [theme.get("name") or "", theme.get("theme_id") or ""]
    terms.extend(theme.get("synonyms") or [])
    terms.extend(synonyms_json.get(theme.get("theme_id"), []) or [])
    terms.extend(theme.get("sub_aspects") or [])
    cleaned = []
    for term in terms:
        value = str(term).strip()
        if value and value.lower() not in {item.lower() for item in cleaned}:
            cleaned.append(value)
    return sorted(cleaned, key=len, reverse=True)


def _excluded(chunk: str, theme: dict, exclusions_json: dict) -> bool:
    phrases = list(theme.get("exclusions") or []) + list(exclusions_json.get(theme.get("theme_id"), []) or [])
    lowered = chunk.lower()
    return any(phrase and phrase.lower() in lowered for phrase in phrases)


def extract_entities(text: str) -> list[dict]:
    """Extract products, brands, and SKUs while strictly ignoring PII placeholders like [EMAIL_1]."""
    placeholder_ranges = [(m.start(), m.end()) for m in PLACEHOLDER_RE.finditer(text or "")]

    def _in_placeholder(start: int, end: int) -> bool:
        return any(start < stop and end > begin for begin, stop in placeholder_ranges)

    # Mask placeholders with equal-length spaces so spaCy NER indices stay aligned
    masked = PLACEHOLDER_RE.sub(lambda m: " " * len(m.group(0)), text or "")
    doc = get_nlp()(masked)
    found: list[dict] = []
    seen: set[tuple[str, str]] = set()
    occupied: list[tuple[int, int]] = []

    for ent in doc.ents:
        if _in_placeholder(ent.start_char, ent.end_char):
            continue
        if ent.label_ not in KEEP_ENTITY_LABELS:
            continue
        clean_text = ent.text.strip()
        if not clean_text or PLACEHOLDER_RE.search(clean_text):
            continue
        label = "BRAND" if clean_text.lower() in BRANDS else ent.label_
        key = (clean_text.lower(), label)
        if key in seen:
            continue
        seen.add(key)
        occupied.append((ent.start_char, ent.end_char))
        found.append({"text": clean_text, "label": label, "start": ent.start_char, "end": ent.end_char})

    for match in SKU_RE.finditer(masked):
        if _in_placeholder(match.start(), match.end()):
            continue
        value = match.group(0)
        key = (value.lower(), "SKU")
        if key in seen:
            continue
        seen.add(key)
        occupied.append((match.start(), match.end()))
        found.append({"text": value, "label": "SKU", "start": match.start(), "end": match.end()})

    for brand in sorted(BRANDS, key=len, reverse=True):
        for match in re.finditer(rf"\b{re.escape(brand)}\b", masked, flags=re.IGNORECASE):
            if _in_placeholder(match.start(), match.end()):
                continue
            if any(match.start() < end and match.end() > start for start, end in occupied):
                continue
            key = (match.group(0).lower(), "BRAND")
            if key in seen:
                continue
            seen.add(key)
            occupied.append((match.start(), match.end()))
            found.append({"text": match.group(0), "label": "BRAND", "start": match.start(), "end": match.end()})

    for product in sorted(PRODUCTS, key=len, reverse=True):
        for match in re.finditer(rf"\b{re.escape(product)}\b", masked, flags=re.IGNORECASE):
            if _in_placeholder(match.start(), match.end()):
                continue
            if any(match.start() < end and match.end() > start for start, end in occupied):
                continue
            key = (match.group(0).lower(), "PRODUCT")
            if key in seen:
                continue
            seen.add(key)
            occupied.append((match.start(), match.end()))
            found.append({"text": match.group(0), "label": "PRODUCT", "start": match.start(), "end": match.end()})

    return found


def match_theme(chunk: str, taxonomy) -> tuple[dict, str] | None:
    from spacy.matcher import Matcher

    nlp = get_nlp()
    matcher = Matcher(nlp.vocab)
    themes: dict[str, dict] = {}
    for theme in taxonomy.themes_json or []:
        theme_id = theme.get("theme_id")
        if not theme_id or theme_id == "other":
            continue
        if _excluded(chunk, theme, taxonomy.exclusions_json or {}):
            continue
        patterns = []
        for term in _theme_terms(theme, taxonomy.synonyms_json or {}):
            tokens = [token for token in term.split() if token]
            if tokens:
                patterns.append([{"LOWER": token.lower()} for token in tokens])
        if patterns:
            matcher.add(theme_id, patterns)
            themes[theme_id] = theme
    doc = nlp(chunk)
    matches = matcher(doc)
    if matches:
        match_id, start, end = max(matches, key=lambda item: (item[2] - item[1], item[1]))
        theme_id = nlp.vocab.strings[match_id]
        theme = themes.get(theme_id)
        if theme:
            return theme, doc[start:end].text
    lowered = chunk.lower()
    for theme in taxonomy.themes_json or []:
        if theme.get("theme_id") == "other":
            continue
        if _excluded(chunk, theme, taxonomy.exclusions_json or {}):
            continue
        for term in _theme_terms(theme, taxonomy.synonyms_json or {}):
            if re.search(rf"\b{re.escape(term.lower())}\b", lowered):
                return theme, term
    products = [row for row in extract_entities(chunk) if row.get("label") == "PRODUCT"]
    if products:
        quality = next(
            (theme for theme in (taxonomy.themes_json or []) if theme.get("theme_id") == "product_quality"),
            None,
        )
        if quality and not _excluded(chunk, quality, taxonomy.exclusions_json or {}):
            return quality, products[0]["text"]
    if GENERIC_REVIEW_RE.search(chunk or ""):
        quality = next(
            (theme for theme in (taxonomy.themes_json or []) if theme.get("theme_id") == "product_quality"),
            None,
        )
        if quality and not _excluded(chunk, quality, taxonomy.exclusions_json or {}):
            return quality, "review"
    return None


def _theme_by_id(taxonomy, theme_id: str) -> dict | None:
    return next((theme for theme in (taxonomy.themes_json or []) if theme.get("theme_id") == theme_id), None)


def infer_theme_id(chunk: str, taxonomy, polarity: str) -> str:
    """Map a clause to a stored taxonomy theme. Sentiment-bearing clauses never default to other."""
    matched = match_theme(chunk, taxonomy)
    if matched:
        return matched[0]["theme_id"]
    if polarity in {"positive", "negative", "mixed"}:
        quality = _theme_by_id(taxonomy, "product_quality")
        if quality:
            return "product_quality"
    return "other"


def _scoring_text(chunk: str) -> str:
    """Drop PII placeholders and identifier digits so incidental tokens cannot swing polarity."""
    text = PLACEHOLDER_RE.sub(" ", normalize_unicode_text(chunk))
    text = re.sub(
        r"\b(?:order|ord|invoice|ticket|confirmation)\s*(?:number|no\.?|num\.?|id|#)?\s*[:#-]?\s*\d{4,}\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    return re.sub(r"\s+", " ", text).strip()


def _has_strong_sentiment_token(text: str) -> bool:
    for raw in re.findall(r"[A-Za-z']+", text or ""):
        score = _ANALYZER.lexicon.get(raw.lower())
        if score is not None and abs(float(score)) >= 1.0:
            return True
    return False


def score_polarity(chunk: str) -> tuple[str, float]:
    """VADER polarity with Unicode normalization, domain negative phrases, and calibrated confidence."""
    norm = _scoring_text(chunk)
    scores = _ANALYZER.polarity_scores(norm)
    compound = float(scores["compound"])
    has_neg_domain = bool(NEGATIVE_DOMAIN_PHRASE_RE.search(norm))
    has_negated_pos = bool(NEGATED_POSITIVE_RE.search(norm))

    if has_neg_domain or has_negated_pos:
        # Domain defect / negated-positive override prevents VADER false-positives like "doesn't fit well"
        if compound > -0.45:
            compound = min(compound - 0.75, -0.58)
            if has_neg_domain and has_negated_pos:
                compound = min(compound, -0.78)
        strength = abs(compound)
        confidence = min(0.96, 0.80 + 0.16 * min(1.0, (strength - 0.35) / 0.50))
        return "negative", round(max(0.76, confidence), 4)

    if scores["pos"] > 0.25 and scores["neg"] > 0.25:
        polarity = "mixed"
        confidence = round(min(0.72, max(0.40, abs(compound) + 0.20)), 4)
        return polarity, confidence
    if compound >= 0.05:
        polarity = "positive"
    elif compound <= -0.05:
        polarity = "negative"
    else:
        polarity = "neutral"
    # Weak incidental positives such as "want" or "number" are not real praise.
    if polarity == "positive" and compound < 0.20 and not _has_strong_sentiment_token(norm):
        polarity = "neutral"
    if polarity == "neutral":
        # Neutral is a real label. High certainty when both poles are quiet.
        if scores["pos"] < 0.15 and scores["neg"] < 0.15:
            return "neutral", 0.74
        return "neutral", 0.56
    strength = abs(compound)
    if strength >= 0.30:
        confidence = min(0.98, 0.78 + 0.20 * min(1.0, (strength - 0.30) / 0.50))
    else:
        confidence = 0.58 + strength
    return polarity, round(min(0.99, max(0.10, confidence)), 4)


def bind_quote_resilient(source: str, candidate: str | None, fallback_clause: str | None = None) -> tuple[str, int, int]:
    """Always bind a verbatim substring of `source` (exact -> case/unicode-normalized -> token regex -> overlap)."""
    cleaned_source = source or ""
    if not cleaned_source.strip():
        return "", 0, 0
    # 1-to-1 Unicode normalization preserves exact character indices against cleaned_source!
    norm_source = normalize_unicode_text(cleaned_source)

    probes: list[str] = []
    for raw in (candidate, fallback_clause):
        if raw and str(raw).strip():
            s = normalize_unicode_text(str(raw).strip())
            probes.append(s)
            trimmed = s.strip(" \"'`.,;:!?")
            if trimmed and trimmed != s:
                probes.append(trimmed)

    # 1. Exact or case-insensitive substring match (using 1-to-1 index mapping)
    lower_source = norm_source.lower()
    for probe in probes:
        idx = norm_source.find(probe)
        if idx < 0:
            idx = lower_source.find(probe.lower())
        if idx >= 0:
            quote = cleaned_source[idx : idx + len(probe)]
            if quote:
                return quote, idx, idx + len(quote)

    # 2. Whitespace-collapsed regex match mapped back to source character spans
    for probe in probes:
        tokens = [re.escape(tok) for tok in re.findall(r"[A-Za-z0-9'\[\]_]+", probe)]
        if tokens:
            pattern = r"\W+".join(tokens)
            match = re.search(pattern, norm_source, flags=re.IGNORECASE)
            if match:
                return cleaned_source[match.start() : match.end()], match.start(), match.end()

    # 3. Best clause overlap fallback in source
    clauses = split_clauses(cleaned_source) or [norm_source.strip()]
    probe_words = set(re.findall(r"[a-z0-9']+", normalize_unicode_text(candidate or fallback_clause or "").lower()))
    best_clause = clauses[0]
    best_score = -1
    for clause in clauses:
        clause_words = set(re.findall(r"[a-z0-9']+", clause.lower()))
        overlap = len(probe_words & clause_words)
        if overlap > best_score:
            best_score = overlap
            best_clause = clause
    idx = norm_source.find(best_clause)
    if idx < 0:
        idx = lower_source.find(best_clause.lower())
    if idx >= 0:
        quote = cleaned_source[idx : idx + len(best_clause)]
        return quote, idx, idx + len(quote)

    # 4. Final fallback: full trimmed source
    trimmed_src = cleaned_source.strip()
    start = cleaned_source.find(trimmed_src)
    return trimmed_src, max(0, start), max(0, start) + len(trimmed_src)


def _expand_compound_aspect_clauses(clauses: list[str], taxonomy) -> list[str]:
    """Split 'A and B' when A and B map to distinct taxonomy aspects (e.g. 'feels cheap and doesn't fit well')."""
    expanded: list[str] = []
    for chunk in clauses:
        if re.search(r"\band\b", chunk, flags=re.IGNORECASE):
            parts = [p.strip(" ,.;:") for p in re.split(r"\band\b", chunk, flags=re.IGNORECASE) if p and p.strip(" ,.;:")]
            if len(parts) >= 2:
                matched_themes = []
                for p in parts:
                    m = match_theme(p, taxonomy)
                    if m:
                        matched_themes.append(m[0]["theme_id"])
                if len(set(matched_themes)) >= 2:
                    expanded.extend(parts)
                    continue
        expanded.append(chunk)
    return expanded


def _label_payload(text: str, chunk: str, theme_id: str, polarity: str, confidence: float) -> dict:
    quote, start, end = bind_quote_resilient(text, chunk, chunk)
    return {
        "theme_id": theme_id,
        "polarity": polarity,
        "quote_text": quote,
        "quote_start": start,
        "quote_end": end,
        "confidence": confidence,
        "needs_review": False,
        "tier": "LOCAL",
        "model_ver": LOCAL_MODEL_VER,
        "intent": classify_intent(chunk)[0],
        "tone": classify_tone(chunk),
    }


def analyze_clauses(text: str, taxonomy) -> tuple[list[dict], list[str]]:
    """Split a comment into clauses and score sentiment, theme, intent, and tone per chunk."""
    raw_clauses = split_clauses(text, taxonomy.regex_split_rules)
    clauses = _expand_compound_aspect_clauses(raw_clauses, taxonomy)
    rows: list[dict] = []
    for chunk in clauses:
        polarity, confidence = score_polarity(chunk)
        theme_id = infer_theme_id(chunk, taxonomy, polarity)
        intent, intent_conf = classify_intent(chunk)
        rows.append(
            {
                "clause": chunk,
                "theme_id": theme_id,
                "polarity": polarity,
                "confidence": confidence,
                "intent": intent,
                "intent_confidence": intent_conf,
                "tone": classify_tone(chunk),
            }
        )
    return rows, clauses


def classify_text_local(text: str, taxonomy) -> tuple[list[dict], list[str]]:
    """Run local spaCy + Unicode-normalized clause split + VADER ABSA. Returns `(labels, clauses)`."""
    chunk_rows, clauses = analyze_clauses(text, taxonomy)
    labels: list[dict] = []
    seen: set[tuple[str, int]] = set()
    for row in chunk_rows:
        polarity = row["polarity"]
        theme_id = row["theme_id"]
        # Keep every sentiment-bearing clause, plus matched/neutral aspect clauses.
        matched = match_theme(row["clause"], taxonomy) is not None
        if not matched and polarity == "neutral":
            continue
        if theme_id == "other" and polarity in {"positive", "negative", "mixed"}:
            theme_id = infer_theme_id(row["clause"], taxonomy, polarity)
        payload = _label_payload(text, row["clause"], theme_id, polarity, row["confidence"])
        key = (payload["theme_id"], payload["quote_start"])
        if key in seen:
            continue
        seen.add(key)
        labels.append(payload)
    if not labels and (text or "").strip():
        polarity, confidence = score_polarity(text)
        theme_id = infer_theme_id(text, taxonomy, polarity)
        labels.append(_label_payload(text, text, theme_id, polarity, confidence))
    return labels, clauses


def compute_overall_sentiment(
    labels: list[dict],
    text: str,
    clauses: list[str] | None = None,
) -> tuple[str, float]:
    """Aggregate sentiment across ALL matched aspects AND unmatched sentiment-bearing clauses."""
    polarities: set[str] = set()
    confs: list[float] = []
    for row in labels or []:
        pol = row.get("polarity")
        if pol in {"positive", "negative", "neutral", "mixed"}:
            polarities.add(pol)
        if row.get("confidence") is not None:
            confs.append(float(row["confidence"]))

    # Also aggregate unmatched sentiment-bearing clauses (e.g. "so I'm disappointed")
    for cl in clauses or []:
        cl_pol, cl_conf = score_polarity(cl)
        if cl_pol in {"positive", "negative"} and cl_conf >= 0.65:
            polarities.add(cl_pol)
            confs.append(cl_conf)

    avg_conf = round(sum(confs) / len(confs), 4) if confs else 0.70
    if "positive" in polarities and "negative" in polarities:
        return "mixed", avg_conf
    if "mixed" in polarities:
        return "mixed", avg_conf
    if "negative" in polarities:
        return "negative", avg_conf
    if "positive" in polarities:
        return "positive", avg_conf
    vader_pol, vader_conf = score_polarity(text)
    return vader_pol, vader_conf


def _rule_intent(text: str) -> str | None:
    lowered = normalize_unicode_text(text).lower()
    if RESOLVED_REFUND_RE.search(lowered):
        # A completed refund is not a refund request.
        for intent, patterns in INTENT_RULES:
            if intent == "refund_request":
                continue
            if any(re.search(pattern, lowered) for pattern in patterns):
                return intent
        polarity, _ = score_polarity(text)
        return "praise" if polarity == "positive" else None
    for intent, patterns in INTENT_RULES:
        if any(re.search(pattern, lowered) for pattern in patterns):
            return intent
    return None


def classify_intent(text: str) -> tuple[str, float]:
    clauses = split_clauses(text) or [text]
    clause_hits: list[tuple[str, float]] = []
    for clause in clauses:
        ruled = _rule_intent(clause)
        if ruled:
            model_intent, model_conf = predict_intent(normalize_unicode_text(clause))
            base_conf = 0.88 if model_intent == ruled else 0.82
            clause_hits.append((ruled, round(max(base_conf, model_conf if model_intent == ruled else base_conf), 4)))
    if clause_hits:
        intent, conf = max(clause_hits, key=lambda row: (INTENT_PRIORITY.get(row[0], 0), row[1]))
        return intent, conf

    norm = normalize_unicode_text(text)
    ruled = _rule_intent(norm)
    if ruled:
        model_intent, model_conf = predict_intent(norm)
        base_conf = 0.88 if model_intent == ruled else 0.82
        return ruled, round(max(base_conf, model_conf if model_intent == ruled else base_conf), 4)

    model_intent, model_conf = predict_intent(norm)
    if model_conf >= 0.55 and model_intent not in {"unknown", "other"}:
        return model_intent, round(model_conf, 4)

    polarity, pol_conf = score_polarity(norm)
    if polarity == "positive" and pol_conf >= 0.75:
        return "praise", round(min(0.86, pol_conf), 4)
    if polarity == "negative" and pol_conf >= 0.75:
        return "product_defect", round(min(0.84, pol_conf), 4)
    return "general_inquiry", round(max(0.62, model_conf), 4)


def classify_tone(text: str) -> str:
    clauses = split_clauses(text) or [text]
    found: list[str] = []
    for clause in clauses:
        lowered = normalize_unicode_text(clause).lower()
        if RESOLVED_REFUND_RE.search(lowered):
            polarity, _ = score_polarity(clause)
            found.append("satisfied" if polarity == "positive" else "neutral")
            continue
        matched = "neutral"
        for tone, patterns in TONE_RULES:
            if any(re.search(pattern, lowered) for pattern in patterns):
                matched = tone
                break
        found.append(matched)
    if not found:
        return "neutral"
    return max(found, key=lambda tone: TONE_PRIORITY.get(tone, 0))


def queue_for_intent(db: Session, workspace_id: UUID, project_id: UUID, intent: str) -> str:
    ensure_default_routing(db, workspace_id, project_id)
    row = db.scalar(
        select(RoutingRule).where(
            RoutingRule.workspace_id == workspace_id,
            RoutingRule.project_id == project_id,
            RoutingRule.intent == intent,
            RoutingRule.active.is_(True),
        )
    )
    if row:
        return row.queue
    return DEFAULT_ROUTING.get(intent, "support_queue")


def save_aspect_labels(
    db: Session,
    item: FeedbackItem,
    taxonomy,
    payloads: list[dict],
    *,
    tier: str,
    model_ver: str,
) -> list[AspectLabel]:
    existing = list(
        db.scalars(
            select(AspectLabel).where(
                AspectLabel.workspace_id == item.workspace_id,
                AspectLabel.feedback_id == item.id,
                AspectLabel.taxonomy_ver == taxonomy.version,
            )
        )
    )
    unused = list(existing)
    rows: list[AspectLabel] = []
    seen_keys: set[tuple[str, int]] = set()
    for payload in payloads:
        q_start = payload.get("quote_start")
        dedup_key = (payload["theme_id"], -1 if q_start is None else int(q_start))
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)
        row = next(
            (
                candidate
                for candidate in unused
                if candidate.theme_id == payload["theme_id"] and candidate.quote_start == q_start
            ),
            None,
        )
        if row is None:
            same_theme = [candidate for candidate in unused if candidate.theme_id == payload["theme_id"]]
            if len(same_theme) == 1:
                row = same_theme[0]
        if row is None:
            row = AspectLabel(
                workspace_id=item.workspace_id,
                project_id=item.project_id,
                feedback_id=item.id,
                taxonomy_ver=taxonomy.version,
                theme_id=payload["theme_id"],
                polarity=payload["polarity"],
                quote_text=payload.get("quote_text"),
                quote_start=q_start,
                quote_end=payload.get("quote_end"),
                tier=payload.get("tier") or tier,
                confidence=payload.get("confidence"),
                model_ver=payload.get("model_ver") or model_ver,
                needs_review=False,
                sku_id=payload.get("sku_id"),
                product_ref=payload.get("product_ref"),
            )
            db.add(row)
        else:
            unused.remove(row)
            row.theme_id = payload["theme_id"]
            row.polarity = payload["polarity"]
            row.quote_text = payload.get("quote_text")
            row.quote_start = q_start
            row.quote_end = payload.get("quote_end")
            row.tier = payload.get("tier") or tier
            row.confidence = payload.get("confidence")
            row.model_ver = payload.get("model_ver") or model_ver
            row.needs_review = False
            row.sku_id = payload.get("sku_id")
            row.product_ref = payload.get("product_ref")
        rows.append(row)
    for leftover in unused:
        if latest_override(db, item.workspace_id, "aspect_labels", leftover.id):
            rows.append(leftover)
            continue
        db.delete(leftover)
    db.flush()
    return rows


def save_signals(
    db: Session,
    item: FeedbackItem,
    *,
    intent: str,
    intent_conf: float,
    tone: str,
    entities: list[dict],
    model_ver: str,
) -> SignalLabel:
    queue = queue_for_intent(db, item.workspace_id, item.project_id, intent)
    existing = db.scalar(
        select(SignalLabel).where(
            SignalLabel.workspace_id == item.workspace_id,
            SignalLabel.feedback_id == item.id,
        )
    )
    if existing:
        existing.stated_intent = intent
        existing.intent_conf = intent_conf
        existing.inferred_tone = tone
        existing.entities_json = entities
        existing.suggested_queue = queue
        existing.model_ver = model_ver
        row = existing
    else:
        row = SignalLabel(
            workspace_id=item.workspace_id,
            project_id=item.project_id,
            feedback_id=item.id,
            stated_intent=intent,
            intent_conf=intent_conf,
            inferred_tone=tone,
            entities_json=entities,
            suggested_queue=queue,
            model_ver=model_ver,
        )
        db.add(row)

    suggestion = db.scalar(
        select(RoutingSuggestion).where(
            RoutingSuggestion.workspace_id == item.workspace_id,
            RoutingSuggestion.feedback_id == item.id,
        )
    )
    if suggestion:
        suggestion.intent = intent
        suggestion.suggested_queue = queue
        suggestion.status = "suggested"
    else:
        db.add(
            RoutingSuggestion(
                workspace_id=item.workspace_id,
                project_id=item.project_id,
                feedback_id=item.id,
                intent=intent,
                suggested_queue=queue,
                status="suggested",
            )
        )
    db.flush()
    return row


def list_labels_for_item(db: Session, item: FeedbackItem) -> list[dict]:
    taxonomy = get_active_taxonomy(db, item.workspace_id, item.project_id)
    rows = list(
        db.scalars(
            select(AspectLabel).where(
                AspectLabel.workspace_id == item.workspace_id,
                AspectLabel.feedback_id == item.id,
                AspectLabel.taxonomy_ver == taxonomy.version,
            )
        )
    )
    return [apply_aspect_override(row, latest_override(db, item.workspace_id, "aspect_labels", row.id)) for row in rows]


def get_signals_for_item(db: Session, item: FeedbackItem) -> dict | None:
    row = db.scalar(
        select(SignalLabel).where(
            SignalLabel.workspace_id == item.workspace_id,
            SignalLabel.feedback_id == item.id,
        )
    )
    if row is None:
        return None
    return apply_signal_override(row, latest_override(db, item.workspace_id, "signal_labels", row.id))


def intent_summary(db: Session, workspace_id: UUID, project_id: UUID) -> dict:
    rows = list(
        db.scalars(
            select(SignalLabel).where(
                SignalLabel.workspace_id == workspace_id,
                SignalLabel.project_id == project_id,
            )
        )
    )
    counts: dict[str, int] = {}
    for row in rows:
        payload = apply_signal_override(row, latest_override(db, workspace_id, "signal_labels", row.id))
        intent = payload["stated_intent"]
        counts[intent] = counts.get(intent, 0) + 1
    return {"total": len(rows), "intents": counts}


def list_routing_rules(db: Session, workspace_id: UUID, project_id: UUID) -> list[dict]:
    ensure_default_routing(db, workspace_id, project_id)
    rows = list(
        db.scalars(
            select(RoutingRule).where(
                RoutingRule.workspace_id == workspace_id,
                RoutingRule.project_id == project_id,
            )
        )
    )
    return [{"id": str(row.id), "intent": row.intent, "queue": row.queue, "active": row.active} for row in rows]


def upsert_routing_rule(db: Session, workspace_id: UUID, project_id: UUID, intent: str, queue: str, active: bool) -> dict:
    row = db.scalar(
        select(RoutingRule).where(
            RoutingRule.workspace_id == workspace_id,
            RoutingRule.project_id == project_id,
            RoutingRule.intent == intent,
        )
    )
    if row is None:
        row = RoutingRule(
            workspace_id=workspace_id,
            project_id=project_id,
            intent=intent,
            queue=queue,
            active=active,
        )
        db.add(row)
    else:
        row.queue = queue
        row.active = active
    db.flush()
    return {"id": str(row.id), "intent": row.intent, "queue": row.queue, "active": row.active}
