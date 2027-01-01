"""OpenAI translator stub. Not implemented in this task."""

from __future__ import annotations

import os

from app.providers.base import TranslationResult, Translator


class OpenAITranslator(Translator):
    def translate(self, text: str, source_lang: str, target_lang: str = "en") -> TranslationResult:
        if not (os.environ.get("OPENAI_API_KEY") or "").strip():
            raise RuntimeError("OpenAI translator is not configured: missing env var OPENAI_API_KEY")
        raise RuntimeError("OpenAI translator is not configured")
