"""Gemini translator. Callers must pass PII-redacted text only."""

from __future__ import annotations

from app.providers.base import TranslationResult, Translator
from app.providers.gemini.client import GeminiClient, gemini_model_name


class GeminiTranslator(Translator):
    def __init__(self, client: GeminiClient | None = None) -> None:
        self.client = client or GeminiClient()

    def translate(self, text: str, source_lang: str, target_lang: str = "en") -> TranslationResult:
        prompt = (
            "Translate the following already PII-redacted text to English.\n"
            "Preserve these placeholders exactly if they appear: "
            "[PERSON_1], [PHONE_1], [EMAIL_1], [ORDER_ID_1], [CARD_1], [IBAN_1], "
            "and any other [TYPE_N] placeholder.\n"
            "Do not add commentary, labels, or quotes.\n"
            "Return JSON only with this shape: {\"translated_text\": \"...\"}.\n"
            f"Source language hint: {source_lang or 'unknown'}.\n"
            f"Target language: {target_lang}.\n"
            "Text:\n"
            f"{text}"
        )
        payload = self.client.generate_json(prompt)
        translated = str(payload.get("translated_text") or "").strip()
        if not translated:
            raise RuntimeError("Gemini translation returned empty text")
        model = self.client.model or gemini_model_name()
        return TranslationResult(
            translated_text=translated,
            source_lang=source_lang,
            target_lang=target_lang,
            provider="gemini",
            model=model,
            engine_ver=model,
        )
