"""Unicode normalization, sentence boundary detection, and clause splitting for ABSA."""

from __future__ import annotations

import re
from functools import lru_cache

DEFAULT_MARKERS = ("but", "however", "although", "yet", "except", "though", "whereas", "lekin", "magar")

# 1-to-1 Unicode typographic normalization table (preserves string length and char offsets!)
_UNICODE_TRANS = str.maketrans(
    {
        "\u2018": "'",  # left single quotation mark ‘
        "\u2019": "'",  # right single quotation mark / curly apostrophe ’
        "\u201a": "'",  # single low-9 quote ‚
        "\u201b": "'",  # single high-reversed-9 quote ‛
        "\u02bc": "'",  # modifier letter apostrophe ʼ
        "\u2032": "'",  # prime ′
        "\u201c": '"',  # left double quote “
        "\u201d": '"',  # right double quote ”
        "\u201e": '"',  # double low-9 quote „
        "\u2013": "-",  # en dash –
        "\u2014": "-",  # em dash —
        "\u2212": "-",  # minus sign −
        "\u00a0": " ",  # non-breaking space
    }
)

PRODUCT_PATTERNS = [
    "headphones",
    "headphone",
    "earbuds",
    "jacket",
    "zipper",
    "zip",
    "shoes",
    "sneakers",
    "boots",
    "shirt",
    "phone",
    "laptop",
    "speaker",
    "mug",
    "watch",
    "charger",
    "backpack",
    "bag",
    "screen",
    "battery",
]


def normalize_unicode_text(text: str | None) -> str:
    """Normalize curly apostrophes, smart quotes, and dashes 1-to-1 for NLP accuracy."""
    if not text:
        return ""
    return text.translate(_UNICODE_TRANS)


@lru_cache
def get_nlp():
    import spacy

    nlp = spacy.load("en_core_web_sm")
    if "entity_ruler" not in nlp.pipe_names:
        ruler = nlp.add_pipe("entity_ruler", before="ner")
        patterns = []
        for product in PRODUCT_PATTERNS:
            patterns.append({"label": "PRODUCT", "pattern": product})
            patterns.append({"label": "PRODUCT", "pattern": product.capitalize()})
        ruler.add_patterns(patterns)
    return nlp


def has_contrastive_marker(text: str, markers: list[str] | None = None) -> bool:
    words = [re.escape(m) for m in (markers or list(DEFAULT_MARKERS)) if m]
    if not words:
        return False
    norm = normalize_unicode_text(text)
    return bool(re.search(r"\b(?:" + "|".join(words) + r")\b", norm, re.IGNORECASE))


def split_sentences(text: str) -> list[str]:
    norm = normalize_unicode_text(text)
    doc = get_nlp()(norm)
    sentences = [sent.text.strip() for sent in doc.sents if sent.text.strip()]
    return sentences or ([norm.strip()] if norm.strip() else [])


def _comma_parts(chunk: str) -> list[str]:
    parts = [part.strip(" ,.;:") for part in re.split(r",\s+", chunk) if part and part.strip(" ,.;:")]
    return parts if len(parts) >= 2 else [chunk]


def split_clauses(text: str, markers: list[str] | None = None) -> list[str]:
    words = [re.escape(marker) for marker in (markers or list(DEFAULT_MARKERS)) if marker]
    if not words:
        chunks: list[str] = []
        for sentence in split_sentences(text):
            chunks.extend(_comma_parts(sentence))
        return chunks
    splitter = re.compile(r"\b(?:" + "|".join(words) + r")\b", re.IGNORECASE)
    chunks = []
    for sentence in split_sentences(text):
        parts = [part.strip(" ,.;:") for part in splitter.split(sentence) if part and part.strip(" ,.;:")]
        for part in parts or [sentence]:
            chunks.extend(_comma_parts(part))
    return chunks
