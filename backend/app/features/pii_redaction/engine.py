"""High-precision in-memory PII firewall: Presidio + spaCy + regex + double-scan verification.

Key design guarantees:
- Strict per-entity confidence thresholds (no low-confidence spaCy guesses).
- Generic Presidio LOCATION NER disabled so cities/countries ("Karachi", "London")
  and brands/products ("Amazon", "Apple", "Checkout", "Jacket") are NEVER falsely redacted.
- Explicit street addresses, person names, emails, phones (incl. Pakistan +92/03xx),
  credit cards, IBANs, CNIC/SSNs, IPv4 addresses, order/account IDs, and custom tenant
  regex rules are redacted with typed placeholders ([PERSON_1], [EMAIL_1], etc.).
- Double-scan verification pass confirms zero residual raw PII.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Iterable
from uuid import UUID

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer, RecognizerRegistry
from presidio_analyzer.nlp_engine import NlpEngineProvider
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import PiiRule

PLACEHOLDER_RE = re.compile(r"\[[A-Z_]+_\d+\]")
ID_LIKE_RE = re.compile(
    r"^(?:INV|INVOICE|ACCT?|ACCOUNT|TCK|TKT|TICKET|ORD|ORDER)[-_A-Z0-9]+$",
    re.IGNORECASE,
)
SKU_RE = re.compile(r"^(?:SKU[-_][A-Z0-9]{1,8}(?:[-_][A-Z0-9]{1,8}){0,2}|[A-Z]{3,}[-_]\d{1,4})$")
VERSION_RE = re.compile(r"^\d+\.\d+(?:\.\d+)?$")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
BUILD_NUMBER_RE = re.compile(r"^\d{12,}$")

# Strict per-entity confidence thresholds for Presidio NER detections
ENTITY_MIN_SCORES: dict[str, float] = {
    "PERSON": 0.75,
    "EMAIL": 0.70,
    "PHONE": 0.75,
    "CARD": 0.75,
    "IBAN": 0.75,
    "CNIC": 0.80,
    "SSN": 0.80,
    "IP": 0.80,
    "ADDRESS": 0.80,
    "ORDER_ID": 0.75,
    "ACCOUNT_ID": 0.75,
    "CUSTOM": 0.70,
}

# Comprehensive allow-list for non-PII business terms, brands, products, cities/countries,
# days/months, and common sentence starters so reviews are never over-redacted.
NON_PII_ALLOWLIST: set[str] = {
    # Common sentence starters / determiners / adjectives / adverbs / verbs
    "a", "an", "the", "this", "that", "these", "those", "there", "here", "where", "when",
    "what", "which", "who", "why", "how", "my", "our", "your", "their", "his", "her", "its",
    "we", "they", "you", "he", "she", "it", "i", "please", "thanks", "thank", "hello", "hi",
    "hey", "dear", "yes", "no", "not", "never", "always", "really", "very", "just", "still",
    "already", "also", "however", "although", "but", "yet", "great", "good", "bad", "worst",
    "best", "nice", "awesome", "amazing", "terrible", "horrible", "poor", "excellent",
    "fast", "slow", "quick", "late", "early", "broken", "damaged", "missing", "wrong",
    "paid", "bought", "ordered", "received", "arrived", "returned", "refunded", "cancelled",
    "love", "loved", "hate", "hated", "like", "liked", "happy", "angry", "frustrated",
    # E-commerce, CX, product & UI terms
    "delivery", "shipping", "shipment", "courier", "package", "parcel", "box", "packaging",
    "support", "service", "customer", "agent", "representative", "helpdesk", "team", "staff",
    "product", "products", "quality", "item", "items", "order", "orders", "invoice", "receipt",
    "account", "ticket", "ref", "reference", "sku", "row", "version", "build", "iban", "card",
    "checkout", "cart", "login", "signup", "website", "app", "mobile", "desktop", "portal",
    "dashboard", "page", "button", "link", "search", "filter", "pricing", "price", "cost",
    "billing", "payment", "refund", "return", "returns", "exchange", "warranty", "discount",
    "coupon", "promo", "subscription", "plan", "tier", "feature", "bug", "issue", "error",
    "crash", "update", "release", "competitor", "rival", "brand", "store", "shop", "seller",
    "vendor", "merchant", "warehouse", "tracking", "status", "email", "phone", "call", "chat",
    "jacket", "zipper", "zip", "shoes", "shoe", "shirt", "pants", "jeans", "dress", "coat",
    "headphones", "headphone", "earbuds", "laptop", "tablet", "watch", "charger", "cable",
    "battery", "screen", "camera", "speaker", "keyboard", "mouse", "bag", "backpack", "size",
    "sizing", "fit", "fabric", "stitching", "color", "colour", "material", "design",
    # Major brands, platforms, couriers, payment gateways, browsers, OS
    "amazon", "apple", "google", "microsoft", "meta", "facebook", "instagram", "twitter",
    "whatsapp", "shopify", "woocommerce", "daraz", "ebay", "walmart", "target", "nike",
    "adidas", "samsung", "sony", "dell", "hp", "lenovo", "asus", "zara", "uniqlo", "ikea",
    "fedex", "dhl", "ups", "usps", "tcs", "leopards", "trax", "postex", "blueex",
    "stripe", "paypal", "visa", "mastercard", "jazzcash", "easypaisa", "sadapay", "nayapay",
    "chrome", "safari", "firefox", "edge", "android", "ios", "iphone", "ipad", "macbook",
    "windows", "linux", "macos", "zendesk", "intercom", "freshdesk", "hubspot", "salesforce",
    # Major cities, regions, countries, languages (NEVER PII in customer feedback)
    "karachi", "lahore", "islamabad", "rawalpindi", "faisalabad", "multan", "peshawar",
    "quetta", "sialkot", "hyderabad", "pakistan", "india", "delhi", "mumbai", "bangalore",
    "dubai", "abudhabi", "uae", "riyadh", "jeddah", "saudi", "qatar", "doha", "london",
    "manchester", "uk", "england", "britain", "paris", "france", "berlin", "munich", "germany",
    "madrid", "barcelona", "spain", "rome", "milan", "italy", "amsterdam", "netherlands",
    "toronto", "vancouver", "canada", "sydney", "melbourne", "australia", "singapore", "tokyo",
    "japan", "china", "beijing", "shanghai", "new", "york", "california", "texas", "chicago",
    "seattle", "boston", "miami", "usa", "america", "europe", "asia", "english", "urdu",
    "arabic", "spanish", "french", "german", "italian", "turkish", "hindi", "unknown",
    # Days & Months
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
    # Address structural nouns & landmarks (never a PERSON name)
    "road", "rd", "street", "st", "avenue", "ave", "boulevard", "blvd", "lane", "ln",
    "drive", "dr", "terrace", "court", "way", "place", "circle", "highway", "expressway",
    "chowk", "shahrah", "house", "flat", "apt", "apartment", "suite", "unit", "plot",
    "floor", "tower", "plaza", "mall", "market", "bazaar", "branch", "center", "centre",
    "block", "sector", "phase", "town", "colony", "society", "enclave", "heights", "residency",
    "garden", "gardens", "park", "scheme", "cantt", "cantonment", "defence", "dha", "pechs",
    "clifton", "gulberg", "gulshan", "johar", "model", "bahria", "askari", "liberty", "main",
    # Common Spanish / French / Roman Urdu words
    "la", "el", "los", "las", "una", "uno", "un", "del", "al", "por", "para", "con", "sin",
    "pero", "fue", "muy", "hoy", "ayer", "le", "les", "des", "dans", "avec", "est", "pas",
    "bohat", "bahut", "lekin", "magar", "mera", "meri", "shukriya", "bilkul", "acha", "kharab",
}

ENTITY_TO_PLACEHOLDER = {
    "PERSON": "PERSON",
    "EMAIL_ADDRESS": "EMAIL",
    "EMAIL": "EMAIL",
    "PHONE_NUMBER": "PHONE",
    "PHONE": "PHONE",
    "CREDIT_CARD": "CARD",
    "CARD": "CARD",
    "IBAN_CODE": "IBAN",
    "IBAN": "IBAN",
    "CNIC": "CNIC",
    "US_SSN": "SSN",
    "SSN": "SSN",
    "IP_ADDRESS": "IP",
    "IP": "IP",
    "ADDRESS": "ADDRESS",
    "LOCATION": "LOCATION",
    "ORDER_ID": "ORDER_ID",
    "ACCOUNT_ID": "ACCOUNT_ID",
    "HANDLE": "HANDLE",
    "CUSTOM": "CUSTOM",
}

PRIORITY = {
    "EMAIL": 100,
    "CNIC": 98,
    "SSN": 97,
    "IBAN": 96,
    "CARD": 95,
    "ACCOUNT_ID": 93,
    "ORDER_ID": 92,
    "IP": 88,
    "PHONE": 85,
    "ADDRESS": 82,
    "CUSTOM": 75,
    "PERSON": 60,
    "LOCATION": 20,
}

BUILTIN_PATTERNS: list[tuple[str, str, int]] = [
    ("EMAIL", r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b", 0),
    ("IBAN", r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]){11,30}\b", 0),
    ("CNIC", r"\b\d{5}-\d{7}-\d\b", 0),
    ("SSN", r"\b\d{3}-\d{2}-\d{4}\b", 0),
    ("CARD", r"(?<!\d)(?:\d[ -]*?){13,19}(?!\d)", 0),
    ("IP", r"\b(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\b", 0),
    ("ACCOUNT_ID", r"\b(?:ACCT|ACCOUNT)[-_ ]?[0-9][A-Z0-9_-]*\b", re.IGNORECASE),
    ("ACCOUNT_ID", r"\bACC[-_][0-9][A-Z0-9_-]*\b", re.IGNORECASE),
    ("ORDER_ID", r"\b(?:INV|INVOICE)[-_][A-Z0-9]+(?:[-_][A-Z0-9]+)*\b", re.IGNORECASE),
    ("ORDER_ID", r"\b(?:ORD|ORDER)[-_]?\d{3,}[A-Z0-9_-]*\b", re.IGNORECASE),
    ("ORDER_ID", r"\b(?:order|ord|invoice|ticket|confirmation)\s*(?:number|no\.?|num\.?|id|#)?\s*[:#-]?\s*\d{4,}\b", re.IGNORECASE),
    ("ORDER_ID", r"\b(?:TCK|TKT|TICKET)[-_]?\d{3,}\b", re.IGNORECASE),
    # Pakistan & international phone numbers
    ("PHONE", r"\+92[\s\-]?3\d{2}[\s\-]?\d{7}\b", 0),
    ("PHONE", r"\b03\d{2}[-\s]?\d{7}\b", 0),
    ("PHONE", r"\b0\d{3}[-\s]?\d{7}\b", 0),
    ("PHONE", r"\+\d{1,3}[\s\-]?\(?\d{2,4}\)?[\s\-]?\d{3,4}[\s\-]?\d{3,4}\b", 0),
    ("PHONE", r"\(\d{3}\)\s?\d{3}[-.\s]\d{4}\b", 0),
    ("PHONE", r"\b\d{3}[-.\s]\d{3}[-.\s]\d{4}\b", 0),
    # Explicit street, road, house, flat, block, sector, phase & housing-society addresses
    # (bare cities/countries like "Karachi" or "London" are deliberately NOT matched here)
    (
        "ADDRESS",
        r"\b(?:House|H\.?\s*No\.?|Flat|Apt|Apartment|Suite|Unit|Plot|Bungalow|Shop|Office)\s*#?\s*[A-Za-z0-9\-/]{1,12}"
        r"(?:[\s,]+(?:(?:DHA|Defence|PECHS|Clifton|Gulberg|Askari|Cantt|Model\s+Town|Johar\s+Town|Bahria\s+Town|Garden\s+Town|Satellite\s+Town|Faisal\s+Town|Gulshan(?:-[A-Za-z]+)?)[\s,]+)?(?:Street|St\.?|Road|Rd\.?|Lane|Ln\.?|Block|Sector|Phase|Tower|Floor)\s*#?\s*[A-Za-z0-9\-/]+)+",
        re.IGNORECASE,
    ),
    (
        "ADDRESS",
        r"\b\d{1,5}[A-Za-z]?\s+[A-Za-z][A-Za-z'\-]+(?:\s+[A-Za-z][A-Za-z'\-]+){0,2}\s+"
        r"(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?|Boulevard|Blvd\.?|Drive|Dr\.?|Lane|Ln\.?|Terrace|Ter\.?|Court|Ct\.?|Way|Place|Pl\.?|Circle|Cir\.?|Highway|Hwy\.?|Expressway|Chowk)\b"
        r"(?:,?\s*(?:Apt|Apartment|Suite|Unit|Flat)\s*#?\s*[A-Za-z0-9\-]+)?",
        re.IGNORECASE,
    ),
    # Shahrah-e-X / Gulshan-e-X / Main Boulevard <Area>
    (
        "ADDRESS",
        r"\bShahrah-e-[A-Za-z]+(?:\s+[A-Za-z]+)?\b",
        re.IGNORECASE,
    ),
    (
        "ADDRESS",
        r"\b(?:Main\s+)?(?:Boulevard|Blvd\.?|Expressway|Highway)\s+[A-Z][A-Za-z'\-]+(?:\s+(?:Phase|Block|Sector|III|II|IV|V|[A-Z0-9\-]+))*\b",
        0,
    ),
    # Named road/street/avenue/boulevard/chowk without a house number (e.g. "Chaudhry road", "Tariq road", "Mall Road")
    (
        "ADDRESS",
        r"\b[A-Z][A-Za-z'\-]{2,20}(?:\s+[A-Z][A-Za-z'\-]{1,20}){0,2}\s+"
        r"(?:Road|Rd\.?|Street|St\.?|Avenue|Ave\.?|Boulevard|Blvd\.?|Drive|Dr\.?|Terrace|Highway|Expressway|Chowk)\b",
        re.IGNORECASE,
    ),
    # Sectors, Phases, Blocks, and named Housing Towns/Colonies (e.g. "DHA Phase 6", "Sector F-7/2, Street 14", "Clifton Block 5", "Johar Town Block C", "Model Town")
    (
        "ADDRESS",
        r"\b(?:DHA|Defence|Bahria\s+Town|PECHS|Clifton|Gulberg|Askari|Cantt)\s+(?:Phase|Block|Sector)\s*[A-Za-z0-9\-/]+\b",
        re.IGNORECASE,
    ),
    (
        "ADDRESS",
        r"\bSector\s+[A-Za-z]{1,2}-?\d{1,2}(?:/\d{1,2})?(?:[\s,]+(?:Street|St\.?|Road|Rd\.?|House|Plot)\s*#?\s*[A-Za-z0-9\-/]+)*\b",
        re.IGNORECASE,
    ),
    (
        "ADDRESS",
        r"\b(?:Street|St\.?)\s*#?\s*\d{1,4}[A-Za-z]?(?:[\s,]+(?:Sector|Block|Phase|DHA|Clifton|PECHS)\s*[A-Za-z0-9\-/]+)*\b",
        re.IGNORECASE,
    ),
    (
        "ADDRESS",
        r"\b(?:Model|Johar|Bahria|Garden|Satellite|Faisal|Wapda|Valencia|Allama\s+Iqbal|North\s+Nazimabad|Federal\s+B)\s+(?:Town|Colony|Area|Society|Enclave|Scheme)\b"
        r"(?:[\s,]+(?:Block|Phase|Sector|Street|St\.?)\s*[A-Za-z0-9\-/]+)*",
        re.IGNORECASE,
    ),
    (
        "ADDRESS",
        r"\b[A-Z][A-Za-z'\-]{2,20}\s+(?:Block|Phase)\s+[A-Za-z0-9\-]{1,6}\b",
        re.IGNORECASE,
    ),
]

# Generic non-address leading words so idioms ("on the road", "long road", "main street" without number? wait: "the road", "this street") are never over-redacted
_ADDRESS_STOP_FIRST_WORDS = {
    "the", "a", "an", "this", "that", "these", "those", "my", "our", "your", "his", "her", "their",
    "on", "in", "at", "to", "by", "for", "from", "of", "off", "down", "up", "across", "along", "near",
    "long", "short", "bad", "good", "great", "wrong", "right", "same", "other", "another", "every",
    "one", "two", "first", "second", "next", "last", "open", "closed", "busy", "quiet", "dirt",
    "fast", "slow", "high", "low", "back", "side", "front", "dead", "end", "no", "any", "some",
    "shipping", "shipped", "deliver", "delivered", "delivering", "delivery", "sent", "send", "sending",
    "customer", "package", "parcel", "order", "item", "product", "courier", "driver", "tracking",
}

# Contextual person name patterns catch short/non-Western names (e.g. "Ali", "Usman", "Sara", "Bilal")
# ONLY when anchored by explicit person-context cues — never matching bare capitalized words!
CONTEXT_PERSON_BEFORE_RE = re.compile(
    r"\b(?i:from|call|called|customer|client|agent|user|contact|named|name\s+is|mr\.?|mrs\.?|ms\.?|dr\.?|recipient|receiver|attn|entrega\s+de|par)\s+"
    r"([A-ZÁÉÍÓÚÑ][a-záéíóúñ]{1,20}(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]{1,20})?)"
)
CONTEXT_PERSON_TO_RE = re.compile(
    r"\b(?i:to)\s+([A-ZÁÉÍÓÚÑ][a-záéíóúñ]{1,20}(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]{1,20})?)(?=\s*(?:[,(]|\b(?:at|on|via)\b))"
)
CONTEXT_PERSON_AFTER_RE = re.compile(
    r"\b([A-ZÁÉÍÓÚÑ][a-záéíóúñ]{1,20}(?:\s+[A-ZÁÉÍÓÚÑ][a-záéíóúñ]{1,20})?)\s+"
    r"(?:called|opened|emailed|messaged|wrote|complained|asked|replied|contacted|reported|said)\b"
)

SPAM_PATTERNS = [
    re.compile(r"\b(buy now|click here|crypto giveaway|free money)\b", re.IGNORECASE),
]


@dataclass
class DetectedSpan:
    start: int
    end: int
    entity_type: str
    text: str
    score: float = 1.0


@dataclass
class RedactionResult:
    redacted_text: str
    entities: list[dict] = field(default_factory=list)
    verified: bool = True
    uncertain: bool = False
    vault_tokens: list[dict] = field(default_factory=list)


@lru_cache
def get_spacy_nlp():
    import spacy

    return spacy.load("en_core_web_sm")


@lru_cache
def get_analyzer() -> AnalyzerEngine:
    provider = NlpEngineProvider(
        nlp_configuration={
            "nlp_engine_name": "spacy",
            "models": [{"lang_code": "en", "model_name": "en_core_web_sm"}],
        }
    )
    nlp_engine = provider.create_engine()
    registry = RecognizerRegistry()
    registry.load_predefined_recognizers(nlp_engine=nlp_engine)
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="ORDER_ID",
            patterns=[
                Pattern("invoice_id", r"\b(?:INV|INVOICE)[-_][A-Z0-9]+(?:[-_][A-Z0-9]+)*\b", 0.9),
                Pattern("ticket_id", r"\b(?:TCK|TKT|TICKET)[-_]?\d{3,}\b", 0.9),
                Pattern("order_id", r"\b(?:ORD|ORDER)[-_]?\d{3,}\b", 0.85),
                Pattern("spoken_order_id", r"\b(?:order|ord|invoice|ticket|confirmation)\s*(?:number|no\.?|num\.?|id|#)?\s*[:#-]?\s*\d{4,}\b", 0.9),
            ],
        )
    )
    registry.add_recognizer(
        PatternRecognizer(
            supported_entity="PHONE_NUMBER",
            patterns=[
                Pattern("pk_local_phone", r"\b03\d{2}[-\s]?\d{7}\b", 0.9),
                Pattern("pk_intl_phone", r"\+92[\s\-]?3\d{2}[\s\-]?\d{7}\b", 0.95),
            ],
        )
    )
    return AnalyzerEngine(nlp_engine=nlp_engine, registry=registry, supported_languages=["en"])


def load_tenant_rules(db: Session, workspace_id: UUID, project_id: UUID) -> list[PiiRule]:
    return list(
        db.scalars(
            select(PiiRule).where(
                PiiRule.workspace_id == workspace_id,
                PiiRule.enabled.is_(True),
                or_(PiiRule.project_id.is_(None), PiiRule.project_id == project_id),
            )
        )
    )


def _placeholder_name(entity_type: str) -> str:
    return ENTITY_TO_PLACEHOLDER.get(entity_type, entity_type if entity_type.isupper() else "CUSTOM")


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def _luhn_ok(digits: str) -> bool:
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse = digits[::-1]
    for index, char in enumerate(reverse):
        number = int(char)
        if index % 2 == 1:
            number *= 2
            if number > 9:
                number -= 9
        total += number
    return total % 10 == 0


def _protected_ranges(text: str) -> list[tuple[int, int]]:
    return [(match.start(), match.end()) for match in PLACEHOLDER_RE.finditer(text)]


def _overlaps_protected(start: int, end: int, ranges: list[tuple[int, int]]) -> bool:
    return any(start < stop and end > begin for begin, stop in ranges)


def _keep_unredacted(value: str, *, is_custom_rule: bool = False) -> bool:
    stripped = value.strip()
    if not stripped:
        return True
    if PLACEHOLDER_RE.fullmatch(stripped):
        return True
    if not is_custom_rule and SKU_RE.fullmatch(stripped) and not ID_LIKE_RE.fullmatch(stripped):
        return True
    if VERSION_RE.fullmatch(stripped) or ISO_DATE_RE.fullmatch(stripped):
        return True
    if BUILD_NUMBER_RE.fullmatch(stripped):
        return True
    return False


def _valid_card(value: str) -> bool:
    digits = _digits(value)
    stripped = value.strip()
    if re.fullmatch(r"\d{5}-\d{7}-\d", stripped):
        return False
    grouped = bool(re.search(r"\d[ -]\d", value))
    if BUILD_NUMBER_RE.fullmatch(stripped) or (len(digits) >= 12 and not grouped and stripped.isdigit()):
        return False
    if grouped and 13 <= len(digits) <= 19:
        return True
    return _luhn_ok(digits)


def _valid_phone(value: str) -> bool:
    digits = _digits(value)
    if not (10 <= len(digits) <= 15):
        return False
    stripped = value.strip()
    if stripped.isdigit() and len(stripped) >= 12 and not stripped.startswith(("92", "00")):
        return False
    if ISO_DATE_RE.fullmatch(stripped) or VERSION_RE.fullmatch(stripped):
        return False
    return True


def _valid_iban(value: str) -> bool:
    compact = re.sub(r"\s+", "", value).upper()
    return bool(re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", compact))


def _classify_identifier(value: str) -> str | None:
    stripped = value.strip().lstrip("#")
    if re.match(r"^(?:ACCT|ACCOUNT|ACC)[-_ ]?\d", stripped, re.IGNORECASE):
        return "ACCOUNT_ID"
    if ID_LIKE_RE.fullmatch(stripped):
        return "ORDER_ID"
    return None


def _is_valid_person_candidate(text: str, non_person_spans: list[tuple[int, int]] | None = None, span: DetectedSpan | None = None) -> bool:
    stripped = text.strip()
    if not stripped or any(ch.isdigit() for ch in stripped) or ID_LIKE_RE.fullmatch(stripped):
        return False
    tokens = [tok.strip(".,;:!?()\"'") for tok in re.split(r"\s+", stripped) if tok.strip(".,;:!?()\"'")]
    if not tokens or len(tokens) > 3:
        return False
    # Every token in a person name must start with an uppercase letter and be alphabetic
    if any(not tok[0].isupper() or not re.fullmatch(r"[A-Za-zÁÉÍÓÚÑáéíóúñ'\-]+", tok) for tok in tokens):
        return False
    # Reject if ANY token is in the non-PII allow-list (cities, brands, products, common words)
    if any(tok.lower() in NON_PII_ALLOWLIST for tok in tokens):
        return False
    # Reject if spaCy explicitly identified this exact span as ORG / GPE / LOC / PRODUCT / FAC / DATE / NORP
    if non_person_spans and span is not None:
        if any(span.start < stop and span.end > begin for begin, stop in non_person_spans):
            return False
    return True


def _non_person_ner_ranges(text: str) -> list[tuple[int, int]]:
    doc = get_spacy_nlp()(text)
    blocked_labels = {"ORG", "GPE", "LOC", "PRODUCT", "FAC", "NORP", "DATE", "TIME", "MONEY", "EVENT", "WORK_OF_ART"}
    return [(ent.start_char, ent.end_char) for ent in doc.ents if ent.label_ in blocked_labels]


def _valid_address(value: str) -> bool:
    stripped = value.strip()
    if len(stripped) < 5:
        return False
    words = [w.strip(".,;:()") for w in stripped.split() if w.strip(".,;:()")]
    if len(words) < 2:
        return False
    # Reject generic idioms ("on the road", "wrong street", "to road")
    if words[0].lower() in _ADDRESS_STOP_FIRST_WORDS:
        return False
    # If all words before the final road noun are stop/generic words, reject
    if len(words) == 2 and words[0].lower() in (_ADDRESS_STOP_FIRST_WORDS | {"in", "my", "no", "so", "be", "is", "it", "we", "he", "she"}):
        return False
    return True


def _trim_address_leading_stops(text: str, span: DetectedSpan) -> DetectedSpan:
    """Strip leading prepositions/verbs accidentally captured by case-insensitive road regexes (e.g. 'to Chaudhry road' -> 'Chaudhry road')."""
    if _placeholder_name(span.entity_type) != "ADDRESS":
        return span
    while True:
        m = re.match(r"^([A-Za-z'\-]+)\s+", span.text)
        if not m:
            break
        first = m.group(1).lower()
        if first in _ADDRESS_STOP_FIRST_WORDS:
            advance = m.end()
            span.start += advance
            span.text = text[span.start : span.end]
        else:
            break
    return span


def _accept_span(
    span: DetectedSpan,
    non_person_ranges: list[tuple[int, int]] | None = None,
    *,
    is_custom_rule: bool = False,
) -> DetectedSpan | None:
    if span.end <= span.start:
        return None
    if _keep_unredacted(span.text, is_custom_rule=is_custom_rule):
        return None
    identifier = _classify_identifier(span.text)
    if identifier:
        span.entity_type = identifier
        span.score = max(span.score, 0.99)
        return span
    kind = _placeholder_name(span.entity_type)
    min_score = ENTITY_MIN_SCORES.get(kind, 0.75)
    if span.score < min_score:
        return None
    if kind == "LOCATION":
        # Generic LOCATION NER is strictly disabled to avoid redacting cities/countries in reviews.
        return None
    if kind == "ADDRESS" and not _valid_address(span.text):
        return None
    if kind == "CARD" and not _valid_card(span.text):
        return None
    if kind == "PHONE" and not _valid_phone(span.text):
        return None
    if kind == "IBAN" and not _valid_iban(span.text):
        return None
    if kind == "PERSON" and not _is_valid_person_candidate(span.text, non_person_ranges, span):
        return None
    span.entity_type = kind
    return span


def _trim_span(text: str, span: DetectedSpan) -> DetectedSpan:
    start, end = span.start, span.end
    while start < end and text[start] in "([{\"'":
        start += 1
    while end > start and text[end - 1] in ".,;:)]}\"'":
        end -= 1
    span.start = start
    span.end = end
    span.text = text[start:end]
    return span


def _regex_spans(text: str, tenant_rules: Iterable[PiiRule]) -> list[DetectedSpan]:
    spans: list[DetectedSpan] = []
    protected = _protected_ranges(text)
    for entity_type, pattern, flags in BUILTIN_PATTERNS:
        for match in re.finditer(pattern, text, flags=flags):
            if _overlaps_protected(match.start(), match.end(), protected):
                continue
            cand = _trim_address_leading_stops(
                text,
                DetectedSpan(match.start(), match.end(), entity_type, match.group(0), 0.99),
            )
            span = _accept_span(cand)
            if span:
                spans.append(span)
    for rule in tenant_rules:
        if not getattr(rule, "enabled", True):
            continue
        try:
            compiled = re.compile(rule.pattern)
        except re.error:
            continue
        for match in compiled.finditer(text):
            if match.end() <= match.start():
                continue
            if _overlaps_protected(match.start(), match.end(), protected):
                continue
            span = _accept_span(
                DetectedSpan(match.start(), match.end(), rule.entity_type, match.group(0), 0.995),
                is_custom_rule=True,
            )
            if span:
                if rule.entity_type in {"ORDER_ID", "ACCOUNT_ID", "CUSTOM", "EMAIL", "PHONE", "CARD", "IBAN", "CNIC", "SSN", "IP"}:
                    identifier = _classify_identifier(span.text)
                    if identifier and rule.entity_type in {"CUSTOM", "PERSON"}:
                        span.entity_type = identifier
                    else:
                        span.entity_type = rule.entity_type
                spans.append(span)
    return spans


def _contextual_person_spans(text: str, non_person_ranges: list[tuple[int, int]]) -> list[DetectedSpan]:
    """Detect person names anchored by explicit person-context cues (e.g. 'Call Usman', 'from Ali', 'to Bilal, ...').

    For strong explicit person cues (Call/Customer/From/Named/...), we rely on NON_PII_ALLOWLIST
    rather than spaCy's GPE/ORG tag because en_core_web_sm often mislabels South Asian names like 'Usman'.
    """
    spans: list[DetectedSpan] = []
    protected = _protected_ranges(text)
    for pattern, trust_cue in (
        (CONTEXT_PERSON_BEFORE_RE, True),
        (CONTEXT_PERSON_TO_RE, True),
        (CONTEXT_PERSON_AFTER_RE, True),
    ):
        for match in pattern.finditer(text):
            start, end = match.start(1), match.end(1)
            candidate = text[start:end]
            if not candidate or not candidate[0].isupper():
                continue
            if _overlaps_protected(start, end, protected):
                continue
            span = _accept_span(
                _trim_span(text, DetectedSpan(start, end, "PERSON", candidate, 0.88)),
                None if trust_cue else non_person_ranges,
            )
            if span:
                spans.append(span)
    return spans


def _presidio_spans(text: str, non_person_ranges: list[tuple[int, int]]) -> list[DetectedSpan]:
    analyzer = get_analyzer()
    protected = _protected_ranges(text)
    # Generic LOCATION is intentionally omitted from entities to prevent false positives on cities/countries.
    results = analyzer.analyze(
        text=text,
        language="en",
        score_threshold=0.70,
        entities=[
            "PERSON",
            "EMAIL_ADDRESS",
            "PHONE_NUMBER",
            "CREDIT_CARD",
            "IBAN_CODE",
            "US_SSN",
            "IP_ADDRESS",
            "ORDER_ID",
        ],
    )
    spans: list[DetectedSpan] = []
    for item in results:
        if _overlaps_protected(item.start, item.end, protected):
            continue
        span = _accept_span(
            _trim_span(
                text,
                DetectedSpan(
                    item.start,
                    item.end,
                    _placeholder_name(item.entity_type),
                    text[item.start : item.end],
                    float(item.score),
                ),
            ),
            non_person_ranges,
        )
        if span:
            spans.append(span)
    return spans


def _merge_spans(spans: list[DetectedSpan]) -> list[DetectedSpan]:
    ordered = sorted(
        spans,
        key=lambda s: (
            s.start,
            -(s.end - s.start),
            -PRIORITY.get(_placeholder_name(s.entity_type), 0),
            -s.score,
        ),
    )
    merged: list[DetectedSpan] = []
    for span in ordered:
        if span.end <= span.start:
            continue
        if PLACEHOLDER_RE.fullmatch(span.text.strip()):
            continue
        if merged and span.start < merged[-1].end:
            current = merged[-1]
            span_rank = (PRIORITY.get(span.entity_type, 0), span.end - span.start, span.score)
            current_rank = (PRIORITY.get(current.entity_type, 0), current.end - current.start, current.score)
            if span.start <= current.start and span_rank > current_rank:
                merged[-1] = span
            continue
        merged.append(span)
    return merged


def _apply_placeholders(text: str, spans: list[DetectedSpan]) -> tuple[str, list[dict]]:
    counters: dict[str, int] = {}
    entities: list[dict] = []
    pieces: list[str] = []
    cursor = 0
    for span in spans:
        kind = _placeholder_name(span.entity_type)
        counters[kind] = counters.get(kind, 0) + 1
        placeholder = f"[{kind}_{counters[kind]}]"
        pieces.append(text[cursor : span.start])
        pieces.append(placeholder)
        entities.append(
            {
                "entity_type": kind,
                "placeholder": placeholder,
                "start": span.start,
                "end": span.end,
                "original": span.text,
            }
        )
        cursor = span.end
    pieces.append(text[cursor:])
    return "".join(pieces), entities


def _coalesce_adjacent_addresses(text: str, spans: list[DetectedSpan]) -> list[DetectedSpan]:
    """Merge consecutive ADDRESS spans separated only by whitespace/comma (e.g. '42 Chaudhry Road, Model Town' -> one [ADDRESS_1])."""
    if len(spans) < 2:
        return spans
    out: list[DetectedSpan] = [spans[0]]
    for nxt in spans[1:]:
        prev = out[-1]
        if prev.entity_type == "ADDRESS" and nxt.entity_type == "ADDRESS":
            gap = text[prev.end : nxt.start]
            if re.fullmatch(r"[\s,/\-]+", gap):
                out[-1] = DetectedSpan(
                    start=prev.start,
                    end=nxt.end,
                    entity_type="ADDRESS",
                    text=text[prev.start : nxt.end],
                    score=max(prev.score, nxt.score),
                )
                continue
        out.append(nxt)
    return out


def _detect_all_spans(text: str, tenant_rules: Iterable[PiiRule]) -> list[DetectedSpan]:
    non_person_ranges = _non_person_ner_ranges(text)
    merged = _merge_spans(
        _regex_spans(text, tenant_rules)
        + _presidio_spans(text, non_person_ranges)
        + _contextual_person_spans(text, non_person_ranges)
    )
    return _coalesce_adjacent_addresses(text, merged)


def redact_text(
    text: str,
    *,
    tenant_rules: Iterable[PiiRule] | None = None,
    vault_originals: bool = False,
) -> RedactionResult:
    rules = list(tenant_rules or [])
    first_pass = _detect_all_spans(text, rules)
    redacted, entities = _apply_placeholders(text, first_pass)
    # Double-scan verification pass: confirm zero residual raw PII remains
    residual = _detect_all_spans(redacted, rules)
    verified = len(residual) == 0
    vault_tokens = []
    if vault_originals:
        for entity in entities:
            vault_tokens.append(
                {
                    "entity_type": entity["entity_type"],
                    "placeholder": entity["placeholder"],
                    "original": entity["original"],
                }
            )
    public_entities = [
        {"entity_type": e["entity_type"], "placeholder": e["placeholder"]} for e in entities
    ]
    return RedactionResult(
        redacted_text=redacted,
        entities=public_entities,
        verified=verified,
        uncertain=not verified,
        vault_tokens=vault_tokens,
    )


def redact_metadata(metadata: dict, tenant_rules: Iterable[PiiRule] | None = None) -> dict:
    redacted = {}
    for key, value in metadata.items():
        if isinstance(value, str) and value.strip():
            redacted[key] = redact_text(value, tenant_rules=tenant_rules).redacted_text
        else:
            redacted[key] = value
    return redacted


def is_spam_or_irrelevant(text: str) -> bool:
    stripped = text.strip()
    if len(stripped) < 3:
        return True
    return any(pattern.search(stripped) for pattern in SPAM_PATTERNS)
