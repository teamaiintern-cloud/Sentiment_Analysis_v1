"""Optional Track B hooks for embeddings and narrative drafting.

Track A (TF-IDF + deterministic SQL) is the default and never requires these
helpers. Track B stays behind INSIGHTS_TRACK_B and must not import PyTorch,
Sentence-Transformers, or call paid APIs unless that flag is explicitly on.
"""

from __future__ import annotations

import os


def track_b_enabled() -> bool:
    raw = (os.getenv("INSIGHTS_TRACK_B") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def embed_aspect_phrases(texts: list[str]) -> list[list[float]] | None:
    """Return dense embeddings when Track B is opted in.

    The default implementation is a no-op so low-RAM CPU runs stay on TF-IDF.
    A later `text-embedding-3-small` client can replace this without changing
    Track A callers.
    """
    if not track_b_enabled() or not texts:
        return None
    return None


def draft_highlight_narrative(card: dict) -> str | None:
    """Optional `gpt-5.4-mini` narrative. Track A cards stay rule-based."""
    if not track_b_enabled() or not card:
        return None
    return None
