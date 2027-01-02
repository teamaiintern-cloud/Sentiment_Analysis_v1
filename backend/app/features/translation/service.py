"""Conditional translation service with strict English bypass.

Rule:
- If detected_language == "en": NEVER call any translation engine.
  Return is_translated=False, translated_text=None, detected_language="en".
- If detected_language != "en": translate the PII-redacted text to English,
  preserving [ENTITY_N] placeholders, applying glossary + cache + post-scan PII verification.
"""

from __future__ import annotations

import hashlib
import re

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.features.pii_redaction.engine import PLACEHOLDER_RE, redact_text
from app.features.translation.language import LanguageGuess, detect_language, normalize_language_code
from app.models import FeedbackTranslationCache, TranslationGlossaryTerm
from app.providers.base import Translator
from app.providers.registry import get_translator

TARGET_LANG = "en"


class TranslationOutcome:
    def __init__(
        self,
        source_lang: str,
        lang_conf: float,
        translated_text: str | None,
        status: str,
        engine_ver: str,
        pii_verified: bool,
        is_translated: bool,
        provider: str | None = None,
        model: str | None = None,
    ) -> None:
        self.source_lang = source_lang
        self.detected_language = source_lang
        self.lang_conf = lang_conf
        self.translated_text = translated_text
        self.english_text = translated_text  # alias for UI/backward compatibility
        self.status = status
        self.engine_ver = engine_ver
        self.pii_verified = pii_verified
        self.is_translated = is_translated
        self.was_translated = is_translated
        self.provider = provider
        self.model = model


def _protect_placeholders(text: str) -> tuple[str, list[str]]:
    found: list[str] = []

    def _replace(match: re.Match) -> str:
        found.append(match.group(0))
        return f"QZXQ{len(found) - 1}QZXQ"

    return PLACEHOLDER_RE.sub(_replace, text), found


def _restore_placeholders(text: str, placeholders: list[str]) -> str:
    restored = text
    for index, placeholder in enumerate(placeholders):
        restored = re.sub(rf"QZXQ\s*{index}\s*QZXQ", placeholder, restored, flags=re.IGNORECASE)
    for placeholder in placeholders:
        if placeholder not in restored:
            restored = f"{restored} {placeholder}".strip()
    return restored


def _apply_glossary(db: Session, workspace_id, project_id, text: str, source_lang: str) -> str:
    rows = list(
        db.scalars(
            select(TranslationGlossaryTerm).where(
                TranslationGlossaryTerm.workspace_id == workspace_id,
                TranslationGlossaryTerm.source_lang == source_lang,
                TranslationGlossaryTerm.target_lang == TARGET_LANG,
                TranslationGlossaryTerm.locked.is_(True),
                or_(TranslationGlossaryTerm.project_id.is_(None), TranslationGlossaryTerm.project_id == project_id),
            )
        )
    )
    updated = text
    for row in rows:
        updated = re.sub(re.escape(row.source_term), row.locked_translation, updated, flags=re.IGNORECASE)
    return updated


def _cache_get(db: Session, workspace_id, sha256_text: str, source_lang: str, engine_version: str) -> str | None:
    row = db.scalar(
        select(FeedbackTranslationCache).where(
            FeedbackTranslationCache.workspace_id == workspace_id,
            FeedbackTranslationCache.sha256_text == sha256_text,
            FeedbackTranslationCache.source_lang == source_lang,
            FeedbackTranslationCache.target_lang == TARGET_LANG,
            FeedbackTranslationCache.engine_version == engine_version,
        )
    )
    return row.translated_text if row else None


def _cache_put(
    db: Session,
    workspace_id,
    sha256_text: str,
    source_lang: str,
    engine_version: str,
    translated: str,
) -> None:
    existing = db.scalar(
        select(FeedbackTranslationCache).where(
            FeedbackTranslationCache.workspace_id == workspace_id,
            FeedbackTranslationCache.sha256_text == sha256_text,
            FeedbackTranslationCache.source_lang == source_lang,
            FeedbackTranslationCache.target_lang == TARGET_LANG,
            FeedbackTranslationCache.engine_version == engine_version,
        )
    )
    if existing:
        existing.translated_text = translated
        return
    db.add(
        FeedbackTranslationCache(
            workspace_id=workspace_id,
            sha256_text=sha256_text,
            source_lang=source_lang,
            target_lang=TARGET_LANG,
            engine_version=engine_version,
            translated_text=translated,
        )
    )


def translate_redacted_text(
    db: Session,
    *,
    workspace_id,
    project_id,
    redacted_text: str,
    tenant_rules=None,
    translator: Translator | None = None,
    source_lang: str | None = None,
) -> TranslationOutcome:
    normalized_lang = normalize_language_code(source_lang)
    guess = LanguageGuess(normalized_lang, 1.0) if normalized_lang else detect_language(redacted_text)

    # STRICT ENGLISH BYPASS RULE: never call any translation engine when detected language is 'en'.
    if guess.lang == "en":
        return TranslationOutcome(
            source_lang="en",
            lang_conf=guess.confidence or 1.0,
            translated_text=None,
            status="not_needed_english",
            engine_ver="skipped_english",
            pii_verified=True,
            is_translated=False,
            provider=None,
            model=None,
        )

    lang = guess.lang if guess.lang else "unknown"
    engine = translator or get_translator()
    sha = hashlib.sha256(redacted_text.encode("utf-8")).hexdigest()
    engine_client = getattr(engine, "client", None)
    cache_version = getattr(engine_client, "model", None) or "translator"
    cached = _cache_get(db, workspace_id, sha, lang, cache_version)
    try:
        if cached:
            english = cached
            provider = "cache"
            model = cache_version
            engine_version = cache_version
        else:
            protected, placeholders = _protect_placeholders(redacted_text)
            result = engine.translate(protected, lang, TARGET_LANG)
            english = _restore_placeholders(result.translated_text, placeholders)
            english = _apply_glossary(db, workspace_id, project_id, english, lang)
            provider = result.provider
            model = result.model
            engine_version = result.engine_ver
        verified = redact_text(english, tenant_rules=tenant_rules)
        english = verified.redacted_text
        if not verified.verified:
            return TranslationOutcome(
                source_lang=lang,
                lang_conf=guess.confidence,
                translated_text=None,
                status="failed",
                engine_ver=engine_version,
                pii_verified=False,
                is_translated=False,
                provider=provider,
                model=model,
            )
        if not cached:
            _cache_put(db, workspace_id, sha, lang, engine_version, english)
        return TranslationOutcome(
            source_lang=lang,
            lang_conf=guess.confidence,
            translated_text=english,
            status="translated",
            engine_ver=engine_version,
            pii_verified=True,
            is_translated=True,
            provider=provider,
            model=model,
        )
    except Exception as exc:
        if "GEMINI_API_KEY" in str(exc):
            raise
        return TranslationOutcome(
            source_lang=lang,
            lang_conf=guess.confidence,
            translated_text=None,
            status="failed",
            engine_ver=cache_version,
            pii_verified=False,
            is_translated=False,
        )
