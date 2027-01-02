"""Module 13.5 Intelligent 4-Stage Product, Multi-SKU, Defect & Offering Resolution Pipeline.

Stages:
  1. Explicit Field Parsing (single `product_sku` OR multi-SKU `product_skus` list/CSV)
  2. Zero-Cost Local Catalog Matching (cached spaCy PhraseMatcher over SKU, product_name, aliases)
     + unmapped random product mention detection
  3. LLM Multi-Product & Defect Enrichment (piggybacked on Module 14 Gemini escalation, $0 extra calls)
     + deterministic local defect code inference
  4. Deterministic `offering_type` classification (`physical_product` | `service` | `mixed` | `general_brand`)
     and clause-level aspect-to-SKU attribution.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.features.catalog.service import normalize_sku, resolve_or_register_sku
from app.features.sentiment.clause_split import get_nlp, normalize_unicode_text
from app.models import FeedbackItem, FeedbackProductLink, ProductCatalogSku

SERVICE_THEMES = {"delivery", "customer_support", "billing_refund", "website_app", "packaging"}
PRODUCT_THEMES = {"product_quality", "sizing_fit"}
SERVICE_INTENTS = {"delivery_issue", "delivery_delay", "billing_issue", "refund_request", "bug_report"}

STANDARD_DEFECT_CODES = {
    "broken_zipper",
    "stitching_defect",
    "runs_small",
    "runs_large",
    "material_quality",
    "damaged_in_transit",
    "wrong_item",
    "missing_parts",
    "defective_hardware",
    "other",
}

DEFECT_INFERENCE_RULES: list[tuple[str, list[str]]] = [
    ("broken_zipper", [r"\bzip(?:per)?\s+(?:broke|broken|snapped|stuck|failed|jammed)\b", r"\bbroken\s+zip(?:per)?\b"]),
    ("stitching_defect", [r"\bstitch(?:ing|es)?\b", r"\bseam\s+(?:ripped|split|torn|came\s+apart)\b", r"\bstrap\s+(?:tore|ripped|broke|snapped)\b", r"\bloose\s+thread"]),
    ("runs_small", [r"\bruns?\s+(?:too\s+)?small\b", r"\btoo\s+(?:small|tight)\b", r"\bdoesn't\s+fit\b", r"\bdidn't\s+fit\b"]),
    ("runs_large", [r"\bruns?\s+(?:too\s+)?large\b", r"\btoo\s+(?:large|big|loose|baggy)\b"]),
    ("damaged_in_transit", [r"\bcrushed\s+box\b", r"\barrived\s+damaged\b", r"\bdamaged\s+in\s+transit\b", r"\bparcel\s+damaged\b", r"\bdented\b", r"\bbroken\s+on\s+arrival\b"]),
    ("wrong_item", [r"\bwrong\s+(?:item|product|size|color|colour|order)\b", r"\bsent\s+(?:the\s+)?wrong\b"]),
    ("missing_parts", [r"\bmissing\s+(?:part|parts|piece|pieces|cable|charger|accessory|accessories|screw)\b", r"\bincomplete\b"]),
    ("defective_hardware", [r"\bbattery\s+(?:died|dead|drains?)\b", r"\bwon't\s+turn\s+on\b", r"\bdead\s+on\s+arrival\b", r"\bstopped\s+working\b", r"\b(?:headphones|speaker|earbuds|charger|laptop)\s+(?:failed|died|broke)\b", r"\bno\s+sound\b", r"\bdefective\b"]),
    ("material_quality", [r"\bfeels?\s+cheap\b", r"\bcheaply\s+made\b", r"\bpoor\s+quality\b", r"\blow\s+quality\b", r"\bbad\s+fabric\b", r"\bfell\s+apart\b"]),
]

# Physical product head nouns for catching unmapped product mentions like "Solar Backpack"
UNMAPPED_PRODUCT_HEADS = (
    "backpack", "jacket", "coat", "parka", "hoodie", "sneakers", "sneaker", "shoes", "shoe", "boots", "boot",
    "headphones", "headphone", "earbuds", "earbud", "speaker", "mug", "bottle", "watch", "wallet", "bag",
    "belt", "shirt", "sweater", "jeans", "pants", "dress", "laptop", "tablet", "charger", "keyboard", "mouse",
    "lamp", "pillow", "blanket", "chair", "toaster", "blender", "kettle", "suitcase", "luggage", "helmet",
)

_UNMAPPED_PRODUCT_RE = re.compile(
    r"\b((?:[A-Z][a-zA-Z0-9\-]{1,20}\s+){1,2}(?:"
    + "|".join(re.escape(w) for w in UNMAPPED_PRODUCT_HEADS)
    + r"))\b",
    re.IGNORECASE,
)

# Stop modifiers that shouldn't start an unmapped product name ("The jacket" != product name "The jacket")
_LEADING_STOP_MODS = {
    "the", "this", "that", "these", "those", "my", "our", "your", "his", "her", "their", "a", "an",
    "new", "old", "bad", "good", "great", "nice", "fast", "slow", "cheap", "broken", "damaged",
    "competitor", "rival", "another", "some", "every", "each", "wrong", "same", "first", "second",
}


@dataclass
class LocalCatalogMatch:
    sku_id: UUID
    sku_code: str
    matched_text: str
    start_char: int
    end_char: int
    confidence: float


# Per-tenant cached PhraseMatcher: key=(workspace_id, project_id) -> (matcher, id_to_sku_map)
_MATCHER_CACHE: dict[tuple[UUID, UUID], tuple[Any, dict[str, tuple[UUID, str]]]] = {}


def invalidate_catalog_matcher(workspace_id: UUID, project_id: UUID) -> None:
    """Refresh local PhraseMatcher cache whenever any SKU or alias changes."""
    _MATCHER_CACHE.pop((workspace_id, project_id), None)


def _get_tenant_matcher(db: Session, workspace_id: UUID, project_id: UUID):
    cache_key = (workspace_id, project_id)
    cached = _MATCHER_CACHE.get(cache_key)
    if cached is not None:
        return cached

    from spacy.matcher import PhraseMatcher

    nlp = get_nlp()
    matcher = PhraseMatcher(nlp.vocab, attr="LOWER")
    id_to_sku: dict[str, tuple[UUID, str]] = {}

    rows = list(
        db.scalars(
            select(ProductCatalogSku).where(
                ProductCatalogSku.workspace_id == workspace_id,
                ProductCatalogSku.project_id == project_id,
                ProductCatalogSku.active.is_(True),
            )
        )
    )
    for row in rows:
        phrases: list[str] = []
        seen_lower: set[str] = set()
        candidates = [row.sku]
        if row.product_name:
            candidates.append(row.product_name)
        for alias in (row.aliases or []):
            if alias and str(alias).strip():
                candidates.append(str(alias).strip())
        for cand in candidates:
            norm = normalize_unicode_text(str(cand)).strip()
            if len(norm) < 2:
                continue
            low = norm.lower()
            if low in seen_lower:
                continue
            seen_lower.add(low)
            phrases.append(norm)
        if phrases:
            rule_key = f"SKU_{row.id}"
            patterns = [nlp.make_doc(p) for p in phrases]
            matcher.add(rule_key, patterns)
            id_to_sku[rule_key] = (row.id, row.sku)

    _MATCHER_CACHE[cache_key] = (matcher, id_to_sku)
    return matcher, id_to_sku


def parse_explicit_skus(
    product_sku: str | None = None,
    product_skus: list[str] | str | None = None,
) -> list[str]:
    """Parse single or comma/semicolon-separated / list multi-SKU inputs into deduplicated uppercase codes."""
    raw_items: list[str] = []
    for src in (product_sku, product_skus):
        if src is None:
            continue
        if isinstance(src, (list, tuple, set)):
            for entry in src:
                if entry is not None:
                    raw_items.extend(re.split(r"[,;]+", str(entry)))
        else:
            raw_items.extend(re.split(r"[,;]+", str(src)))
    out: list[str] = []
    seen: set[str] = set()
    for token in raw_items:
        norm = normalize_sku(token)
        if norm and norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def match_catalog_products_local(
    db: Session,
    workspace_id: UUID,
    project_id: UUID,
    text: str,
) -> list[LocalCatalogMatch]:
    """Stage 2: Zero-cost (<5 ms) PhraseMatcher against active catalog SKUs, names, and aliases."""
    norm_text = normalize_unicode_text(text)
    if not norm_text.strip():
        return []
    matcher, id_to_sku = _get_tenant_matcher(db, workspace_id, project_id)
    if not id_to_sku:
        return []
    nlp = get_nlp()
    doc = nlp(norm_text)
    raw_matches = matcher(doc)
    if not raw_matches:
        return []

    # Sort longest span first to resolve overlapping aliases cleanly
    spans = []
    for match_id, start, end in raw_matches:
        rule_key = nlp.vocab.strings[match_id]
        sku_pair = id_to_sku.get(rule_key)
        if not sku_pair:
            continue
        span = doc[start:end]
        spans.append((span.end_char - span.start_char, span.start_char, span.end_char, span.text, sku_pair[0], sku_pair[1]))
    spans.sort(key=lambda s: (-s[0], s[1]))

    selected: list[LocalCatalogMatch] = []
    occupied: list[tuple[int, int]] = []
    for _length, s_char, e_char, matched_txt, sku_id, sku_code in spans:
        if any(s_char < o_end and e_char > o_start for o_start, o_end in occupied):
            continue
        occupied.append((s_char, e_char))
        conf = 0.99 if matched_txt.strip().upper() == sku_code.upper() else 0.94
        selected.append(
            LocalCatalogMatch(
                sku_id=sku_id,
                sku_code=sku_code,
                matched_text=matched_txt,
                start_char=s_char,
                end_char=e_char,
                confidence=conf,
            )
        )
    selected.sort(key=lambda m: m.start_char)
    return selected


def detect_unmapped_product_mentions(
    text: str,
    matched_spans: list[tuple[int, int]],
) -> list[str]:
    """Detect named product mentions (e.g. 'Solar Backpack') not yet registered in product_catalog_skus."""
    norm = normalize_unicode_text(text)
    mentions: list[str] = []
    seen: set[str] = set()
    for match in _UNMAPPED_PRODUCT_RE.finditer(norm):
        s_char, e_char = match.start(1), match.end(1)
        if any(s_char < o_end and e_char > o_start for o_start, o_end in matched_spans):
            continue
        phrase = match.group(1).strip()
        words = phrase.split()
        # Strip leading articles / generic adjectives ("The Solar Backpack" -> "Solar Backpack")
        while len(words) > 1 and words[0].lower() in _LEADING_STOP_MODS:
            words.pop(0)
        # Require at least one proper/distinctive modifier + product head noun (e.g. "Solar Backpack")
        if len(words) < 2:
            continue
        if not words[0][0].isupper():
            continue
        cleaned = " ".join(words)
        low = cleaned.lower()
        if low not in seen:
            seen.add(low)
            mentions.append(cleaned)
    return mentions


def infer_defect_code(text: str | None) -> str | None:
    """Deterministic local defect code inference from redacted return/feedback text."""
    norm = normalize_unicode_text(text or "").lower()
    if not norm.strip():
        return None
    for code, patterns in DEFECT_INFERENCE_RULES:
        if any(re.search(pat, norm) for pat in patterns):
            return code
    return None


def upsert_product_link(
    db: Session,
    *,
    workspace_id: UUID,
    project_id: UUID,
    feedback_id: UUID,
    sku_id: UUID | None,
    sku_code: str | None,
    raw_product_mention: str | None,
    match_source: str,
    confidence: float,
) -> FeedbackProductLink:
    if sku_id is not None:
        existing = db.scalar(
            select(FeedbackProductLink).where(
                FeedbackProductLink.feedback_id == feedback_id,
                FeedbackProductLink.sku_id == sku_id,
            )
        )
        if existing:
            if confidence > float(existing.confidence or 0):
                existing.confidence = round(confidence, 4)
                existing.match_source = match_source
            if raw_product_mention and not existing.raw_product_mention:
                existing.raw_product_mention = raw_product_mention
            db.flush()
            return existing
    elif raw_product_mention:
        existing = db.scalar(
            select(FeedbackProductLink).where(
                FeedbackProductLink.feedback_id == feedback_id,
                FeedbackProductLink.sku_id.is_(None),
                FeedbackProductLink.raw_product_mention == raw_product_mention,
            )
        )
        if existing:
            return existing

    row = FeedbackProductLink(
        workspace_id=workspace_id,
        project_id=project_id,
        feedback_id=feedback_id,
        sku_id=sku_id,
        sku_code=sku_code,
        raw_product_mention=raw_product_mention,
        match_source=match_source,
        confidence=round(max(0.0, min(1.0, confidence)), 4),
    )
    db.add(row)
    db.flush()
    return row


def resolve_products_on_ingest(
    db: Session,
    *,
    item: FeedbackItem,
    explicit_skus: list[str],
    product_name: str | None = None,
    brand: str | None = None,
    category_name: str | None = None,
    match_source: str = "explicit_input",
) -> list[FeedbackProductLink]:
    """Stages 1 & 2 during ingestion: register explicit SKUs + run zero-cost local PhraseMatcher."""
    links: list[FeedbackProductLink] = []
    registered_any = False

    # Stage 1: Explicit SKU(s)
    for idx, code in enumerate(explicit_skus):
        # Apply explicit product_name only when a single SKU was given (don't overwrite multi-SKU names!)
        p_name = product_name if len(explicit_skus) == 1 else None
        existed_before = db.scalar(
            select(ProductCatalogSku.id).where(
                ProductCatalogSku.workspace_id == item.workspace_id,
                ProductCatalogSku.project_id == item.project_id,
                ProductCatalogSku.sku == code,
            )
        )
        cat_row = resolve_or_register_sku(
            db,
            item.workspace_id,
            item.project_id,
            sku=code,
            product_name=p_name,
            brand=brand,
            category_name=category_name,
            text_hint=item.redacted_original if len(explicit_skus) == 1 else None,
        )
        if cat_row is not None:
            if existed_before is None:
                registered_any = True
            links.append(
                upsert_product_link(
                    db,
                    workspace_id=item.workspace_id,
                    project_id=item.project_id,
                    feedback_id=item.id,
                    sku_id=cat_row.id,
                    sku_code=cat_row.sku,
                    raw_product_mention=cat_row.product_name or cat_row.sku,
                    match_source=match_source,
                    confidence=1.0,
                )
            )
            if idx == 0:
                item.product_sku = cat_row.sku
                item.catalog_sku_id = cat_row.id

    if registered_any:
        invalidate_catalog_matcher(item.workspace_id, item.project_id)

    # Stage 2: Local Catalog PhraseMatcher (zero cost, <5 ms)
    local_matches = match_catalog_products_local(db, item.workspace_id, item.project_id, item.redacted_original or "")
    matched_spans = [(m.start_char, m.end_char) for m in local_matches]
    for m in local_matches:
        link = upsert_product_link(
            db,
            workspace_id=item.workspace_id,
            project_id=item.project_id,
            feedback_id=item.id,
            sku_id=m.sku_id,
            sku_code=m.sku_code,
            raw_product_mention=m.matched_text,
            match_source="local_entity_ruler",
            confidence=m.confidence,
        )
        if all(existing.id != link.id for existing in links):
            links.append(link)
        if item.catalog_sku_id is None:
            item.catalog_sku_id = m.sku_id
            item.product_sku = m.sku_code

    # Unmapped product mention capture (only when no explicit SKU covered the mention)
    if not explicit_skus:
        unmapped = detect_unmapped_product_mentions(item.redacted_original or "", matched_spans)
        for mention in unmapped:
            link = upsert_product_link(
                db,
                workspace_id=item.workspace_id,
                project_id=item.project_id,
                feedback_id=item.id,
                sku_id=None,
                sku_code=None,
                raw_product_mention=mention,
                match_source="local_entity_ruler",
                confidence=0.72,
            )
            links.append(link)

    # Explicit product/category labels from CSV/JSON still need a visible product link.
    explicit_mention = (product_name or category_name or "").strip()
    if explicit_mention and not explicit_skus:
        already = any(
            (lnk.raw_product_mention or "").strip().lower() == explicit_mention.lower()
            or (lnk.sku_code or "").strip().lower() == explicit_mention.lower()
            for lnk in links
        )
        if not already:
            links.append(
                upsert_product_link(
                    db,
                    workspace_id=item.workspace_id,
                    project_id=item.project_id,
                    feedback_id=item.id,
                    sku_id=None,
                    sku_code=None,
                    raw_product_mention=explicit_mention,
                    match_source=match_source,
                    confidence=0.9,
                )
            )

    db.flush()
    return links


def merge_llm_mentioned_products(
    db: Session,
    item: FeedbackItem,
    mentioned_products: list[dict] | None,
) -> list[FeedbackProductLink]:
    """Stage 3: Merge LLM-extracted mentioned_products into feedback_product_links."""
    if not mentioned_products:
        return []
    if (item.dataset_type or "owned") == "competitor":
        created: list[FeedbackProductLink] = []
        for prod in mentioned_products:
            if not isinstance(prod, dict):
                continue
            raw_name = str(prod.get("raw_name") or prod.get("name") or "").strip()
            if raw_name and len(raw_name) >= 3:
                created.append(
                    upsert_product_link(
                        db,
                        workspace_id=item.workspace_id,
                        project_id=item.project_id,
                        feedback_id=item.id,
                        sku_id=None,
                        sku_code=None,
                        raw_product_mention=raw_name,
                        match_source="competitor_product",
                        confidence=0.75,
                    )
                )
        db.flush()
        return created
    catalog_rows = list(
        db.scalars(
            select(ProductCatalogSku).where(
                ProductCatalogSku.workspace_id == item.workspace_id,
                ProductCatalogSku.project_id == item.project_id,
                ProductCatalogSku.active.is_(True),
            )
        )
    )
    by_term: dict[str, ProductCatalogSku] = {}
    for row in catalog_rows:
        by_term[row.sku.lower()] = row
        if row.product_name:
            by_term[row.product_name.strip().lower()] = row
        for alias in (row.aliases or []):
            if alias and str(alias).strip():
                by_term[str(alias).strip().lower()] = row

    created: list[FeedbackProductLink] = []
    for prod in mentioned_products:
        if not isinstance(prod, dict):
            continue
        raw_name = str(prod.get("raw_name") or prod.get("name") or "").strip()
        matched_sku_str = normalize_sku(prod.get("matched_sku") or prod.get("sku"))
        found: ProductCatalogSku | None = None
        if matched_sku_str and matched_sku_str.lower() in by_term:
            found = by_term[matched_sku_str.lower()]
        elif raw_name and raw_name.lower() in by_term:
            found = by_term[raw_name.lower()]
        else:
            # Substring match against catalog aliases/names
            low_raw = raw_name.lower()
            for term, crow in by_term.items():
                if len(term) >= 4 and (term in low_raw or low_raw in term):
                    found = crow
                    break
        if found is not None:
            link = upsert_product_link(
                db,
                workspace_id=item.workspace_id,
                project_id=item.project_id,
                feedback_id=item.id,
                sku_id=found.id,
                sku_code=found.sku,
                raw_product_mention=raw_name or found.product_name or found.sku,
                match_source="llm_extracted",
                confidence=0.88,
            )
            created.append(link)
            if item.catalog_sku_id is None:
                item.catalog_sku_id = found.id
                item.product_sku = found.sku
        elif raw_name and len(raw_name) >= 3:
            # Check not already linked to a mapped SKU with overlapping mention
            existing_links = list(
                db.scalars(
                    select(FeedbackProductLink).where(FeedbackProductLink.feedback_id == item.id)
                )
            )
            already_covered = any(
                (l.raw_product_mention and raw_name.lower() in l.raw_product_mention.lower())
                or (l.sku_code and raw_name.upper() == l.sku_code.upper())
                for l in existing_links
            )
            if not already_covered:
                link = upsert_product_link(
                    db,
                    workspace_id=item.workspace_id,
                    project_id=item.project_id,
                    feedback_id=item.id,
                    sku_id=None,
                    sku_code=None,
                    raw_product_mention=raw_name,
                    match_source="llm_extracted",
                    confidence=0.75,
                )
                created.append(link)
    db.flush()
    return created


def bind_aspects_to_skus(
    db: Session,
    item: FeedbackItem,
    text: str,
    labels: list[dict],
) -> list[dict]:
    """Attach `sku_id` and `product_ref` to product aspects so multi-product reviews never cross-pollute."""
    if (item.dataset_type or "owned") == "competitor":
        mention = None
        for link in db.scalars(select(FeedbackProductLink).where(FeedbackProductLink.feedback_id == item.id)):
            mention = link.raw_product_mention or mention
        mention = mention or (item.metadata_json or {}).get("product_name") or (item.metadata_json or {}).get("competitor_product_name")
        for lbl in labels:
            lbl["sku_id"] = None
            if mention and lbl.get("theme_id") not in SERVICE_THEMES and not lbl.get("product_ref"):
                lbl["product_ref"] = mention
        return labels

    links = list(
        db.scalars(
            select(FeedbackProductLink).where(FeedbackProductLink.feedback_id == item.id)
        )
    )
    mapped_links = [l for l in links if l.sku_id is not None]
    if not mapped_links:
        # Still keep unmapped mention ref on product aspects if one exists
        unmapped = [l for l in links if l.sku_id is None and l.raw_product_mention]
        if len(unmapped) == 1:
            for lbl in labels:
                if lbl.get("theme_id") not in SERVICE_THEMES and not lbl.get("product_ref"):
                    lbl["product_ref"] = unmapped[0].raw_product_mention
        return labels

    catalog_rows = {
        row.id: row
        for row in db.scalars(
            select(ProductCatalogSku).where(
                ProductCatalogSku.id.in_([l.sku_id for l in mapped_links if l.sku_id])
            )
        )
    }

    # Build lookup terms per mapped SKU
    sku_terms: list[tuple[UUID, str, list[str]]] = []
    for link in mapped_links:
        assert link.sku_id is not None
        crow = catalog_rows.get(link.sku_id)
        terms = [link.sku_code or ""]
        if link.raw_product_mention:
            terms.append(link.raw_product_mention)
        if crow:
            terms.append(crow.sku)
            if crow.product_name:
                terms.append(crow.product_name)
            terms.extend(str(a) for a in (crow.aliases or []) if a)
        clean_terms = sorted({normalize_unicode_text(t).strip().lower() for t in terms if t and len(t.strip()) >= 2}, key=len, reverse=True)
        sku_terms.append((link.sku_id, crow.sku if crow else (link.sku_code or ""), clean_terms))

    # Also compute exact local mention spans in `text` for proximity disambiguation
    local_matches = match_catalog_products_local(db, item.workspace_id, item.project_id, text)
    mapped_ids = {l.sku_id for l in mapped_links}
    local_matches = [m for m in local_matches if m.sku_id in mapped_ids]

    for lbl in labels:
        if lbl.get("theme_id") in SERVICE_THEMES:
            lbl["sku_id"] = None
            lbl["product_ref"] = None
            continue

        # 1. Explicit product_ref from LLM
        llm_ref = normalize_unicode_text(str(lbl.get("product_ref") or "")).strip().lower()
        bound: tuple[UUID, str] | None = None
        if llm_ref:
            for sid, scode, terms in sku_terms:
                if llm_ref == scode.lower() or any(t in llm_ref or llm_ref in t for t in terms):
                    bound = (sid, scode)
                    break

        # 2. Direct mention inside the aspect's quote_text
        if bound is None:
            q_low = normalize_unicode_text(lbl.get("quote_text") or "").lower()
            for sid, scode, terms in sku_terms:
                if any(t in q_low for t in terms):
                    bound = (sid, scode)
                    break

        # 3. Nearest preceding/overlapping SKU mention span in full text
        if bound is None and local_matches and lbl.get("quote_start") is not None:
            q_start = int(lbl["quote_start"])
            q_end = int(lbl.get("quote_end") or q_start)
            overlapping = [m for m in local_matches if m.start_char <= q_end and m.end_char >= q_start]
            if overlapping:
                bound = (overlapping[0].sku_id, overlapping[0].sku_code)
            else:
                preceding = [m for m in local_matches if m.start_char <= q_start]
                nearest = preceding[-1] if preceding else min(local_matches, key=lambda m: abs(m.start_char - q_start))
                bound = (nearest.sku_id, nearest.sku_code)

        # 4. Single linked physical SKU fallback
        if bound is None and len(sku_terms) == 1:
            bound = (sku_terms[0][0], sku_terms[0][1])

        if bound is not None:
            lbl["sku_id"] = bound[0]
            lbl["product_ref"] = bound[1]
    return labels


def classify_offering_type(
    db: Session,
    item: FeedbackItem,
    labels: list[dict],
    intent: str | None = None,
) -> str:
    """Stage 4: Deterministic 4-way offering_type classification."""
    links = list(
        db.scalars(
            select(FeedbackProductLink).where(FeedbackProductLink.feedback_id == item.id)
        )
    )
    has_physical = bool(links) or bool(item.catalog_sku_id or item.product_sku)
    themes = {str(lbl.get("theme_id") or "") for lbl in (labels or [])}
    has_service = bool(themes & SERVICE_THEMES) or ((intent or "") in SERVICE_INTENTS)

    if has_physical and has_service:
        return "mixed"
    if has_physical:
        return "physical_product"
    if has_service:
        return "service"
    return "general_brand"
