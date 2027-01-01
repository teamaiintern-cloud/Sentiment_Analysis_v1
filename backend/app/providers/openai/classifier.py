"""OpenAI classifier stub. Works only after OPENAI_API_KEY is configured."""

from __future__ import annotations

import os

from app.providers.base import ClassificationLLMResult, ClassifierLLM


class OpenAIClassifier(ClassifierLLM):
    def is_configured(self) -> bool:
        return bool((os.environ.get("OPENAI_API_KEY") or "").strip())

    def classify_feedback(
        self,
        text: str,
        taxonomy_themes: list[dict],
        allowed_intents: list[str],
        allowed_tones: list[str],
    ) -> ClassificationLLMResult:
        if not self.is_configured():
            raise RuntimeError("OpenAI classifier is not configured: missing env var OPENAI_API_KEY")
        raise RuntimeError("OpenAI classifier is not configured")
