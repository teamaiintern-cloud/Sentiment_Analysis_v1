"""Deterministic language detection using langdetect (DetectorFactory.seed = 0).

Includes explicit handling for:
- PII placeholders ([PERSON_1], etc.) stripped prior to detection
- Urdu vs Arabic script detection
- Roman Urdu detection (e.g. 'Delivery bohat late thi')
- Short-phrase English stabilization so 2-6 word English reviews are not misclassified
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from langdetect import DetectorFactory, LangDetectException, detect_langs

from app.features.pii_redaction.engine import PLACEHOLDER_RE

DetectorFactory.seed = 0

URDU_SCRIPT_CHARS_RE = re.compile(r"[\u0679\u0688\u0691\u06BA\u06D2\u06BE\u067E\u0686\u0698\u06AF\u06C1]")
ARABIC_SCRIPT_RE = re.compile(r"[\u0600-\u06FF]")
NON_ASCII_LATIN_RE = re.compile(r"[áéíóúñüàâæçèêëîïôœùûÿäöüß]")
WORD_RE = re.compile(r"[A-Za-z']+")

ROMAN_URDU_STRONG = {
    "bohat", "bahut", "bht", "kharab", "bekar", "shukriya", "zabardast", "wapis",
    "lekin", "magar", "bilkul", "nahi", "nhi", "acha", "accha", "bura", "paise",
    "paisa", "aaya", "gaya", "gayi", "milna", "chahiye", "mera", "meri", "mere",
    "apka", "aapka", "bhai", "yaar", "jaldi", "deri", "toot", "toota", "tooti",
}
ROMAN_URDU_WEAK = {"thi", "tha", "thay", "hai", "hain", "ho", "aur", "par", "se", "ko", "ka", "ki", "ke"}

COMMON_EN_WORDS = {
    "the", "is", "are", "was", "were", "a", "an", "and", "or", "but", "not", "no", "very",
    "this", "that", "it", "my", "our", "your", "for", "with", "from", "about", "on", "in",
    "to", "of", "at", "by", "have", "has", "had", "need", "want", "love", "loved", "like",
    "great", "good", "bad", "fast", "slow", "late", "early", "broken", "broke", "failed",
    "cheap", "expensive", "nice", "terrible", "awesome", "horrible", "poor", "excellent",
    "delivery", "shipping", "package", "parcel", "courier", "support", "service", "quality",
    "product", "jacket", "zipper", "zip", "headphones", "shoes", "shirt", "order", "refund",
    "billing", "price", "checkout", "app", "website", "arrived", "received", "feels", "works",
    "working", "today", "yesterday", "week", "day", "please", "thanks", "thank", "helpful",
    "competitor", "size", "fit", "small", "large", "tight", "loose", "damaged", "missing",
}
FOREIGN_STOPWORDS = {
    "la", "el", "los", "las", "una", "pero", "fue", "muy", "para", "con", "sin", "entrega",
    "rapida", "rápida", "cremallera", "rompio", "rompió", "servicio", "producto", "pedido",
    "le", "les", "des", "une", "etait", "était", "livraison", "colis", "avec", "pour", "dans",
    "tres", "très", "mauvais", "bon", "rapide", "der", "die", "das", "und", "ist", "war",
    "sehr", "nicht", "aber", "lieferung", "schlecht", "gut", "schnell", "paket", "qualitat",
    "qualität", "molto", "buono", "cattivo", "consegna", "veloce", "lento", "muito", "bom",
}


LANGUAGE_NAME_TO_CODE = {
    "english": "en",
    "spanish": "es",
    "french": "fr",
    "german": "de",
    "urdu": "ur",
    "arabic": "ar",
    "hindi": "hi",
    "chinese": "zh",
}


@dataclass
class LanguageGuess:
    lang: str
    confidence: float


def normalize_language_code(raw: str | None) -> str | None:
    if not raw:
        return None
    value = str(raw).strip().lower()
    if not value:
        return None
    if value in LANGUAGE_NAME_TO_CODE:
        return LANGUAGE_NAME_TO_CODE[value]
    if value == "ur-latn":
        return value
    if "-" in value:
        return value.split("-")[0]
    return value


def _is_roman_urdu(tokens: list[str]) -> bool:
    strong_hits = sum(1 for tok in tokens if tok in ROMAN_URDU_STRONG)
    weak_hits = sum(1 for tok in tokens if tok in ROMAN_URDU_WEAK)
    if strong_hits >= 1 and (strong_hits + weak_hits) >= 2:
        return True
    if strong_hits >= 2:
        return True
    return False


def detect_language(text: str) -> LanguageGuess:
    cleaned = PLACEHOLDER_RE.sub(" ", text or "").strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return LanguageGuess("unknown", 0.0)

    # Non-Latin Urdu vs Arabic script
    if ARABIC_SCRIPT_RE.search(cleaned):
        if URDU_SCRIPT_CHARS_RE.search(cleaned):
            return LanguageGuess("ur", 0.96)
        return LanguageGuess("ar", 0.92)

    ascii_words = [w.lower() for w in WORD_RE.findall(cleaned)]
    if ascii_words and _is_roman_urdu(ascii_words):
        return LanguageGuess("ur-latn", 0.92)

    # Run deterministic langdetect
    detected: list[tuple[str, float]] = []
    try:
        candidates = detect_langs(cleaned)
        detected = [(c.lang.lower(), float(c.prob)) for c in candidates]
    except LangDetectException:
        detected = []

    has_foreign_diacritics = bool(NON_ASCII_LATIN_RE.search(cleaned))
    en_hits = sum(1 for w in ascii_words if w in COMMON_EN_WORDS)
    foreign_hits = sum(1 for w in ascii_words if w in FOREIGN_STOPWORDS)

    if not detected:
        if ascii_words and en_hits > 0 and foreign_hits == 0 and not has_foreign_diacritics:
            return LanguageGuess("en", 0.85)
        return LanguageGuess("unknown", 0.2)

    top_lang, top_prob = detected[0]
    en_prob = next((prob for lang, prob in detected if lang == "en"), 0.0)

    # Short ASCII English stabilization (langdetect often guesses nl/it/da/no/af/sv on 2-6 word English phrases)
    if (
        top_lang != "en"
        and not has_foreign_diacritics
        and foreign_hits == 0
        and ascii_words
        and len(ascii_words) <= 8
    ):
        en_ratio = en_hits / max(len(ascii_words), 1)
        if en_prob >= 0.20 or en_ratio >= 0.45 or (en_hits >= 2 and top_prob < 0.95):
            return LanguageGuess("en", max(0.85, round(en_prob or en_ratio, 4)))

    # Normalize regional variants like zh-cn -> zh
    normalized = top_lang.split("-")[0] if top_lang not in {"ur-latn"} else top_lang
    return LanguageGuess(normalized, round(min(0.9999, max(0.0, top_prob)), 4))
