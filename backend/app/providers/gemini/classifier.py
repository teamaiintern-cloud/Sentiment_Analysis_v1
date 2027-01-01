"""Gemini ABSA + signal classifier fallback. Callers must pass PII-redacted text only."""

from __future__ import annotations

import os

from app.core.config import get_settings
from app.providers.base import ClassificationLLMResult, ClassifierLLM
from app.providers.gemini.client import GeminiClient, gemini_model_name


class GeminiClassifier(ClassifierLLM):
    provider = "gemini"

    @property
    def model(self) -> str:
        return gemini_model_name()

    def is_configured(self) -> bool:
        env_key = (os.environ.get("GEMINI_API_KEY") or "").strip().strip('"').strip("'")
        if env_key:
            return True
        try:
            settings_key = (get_settings().gemini_api_key or "").strip().strip('"').strip("'")
            return bool(settings_key)
        except Exception:
            return False

    def classify_feedback(
        self,
        text: str,
        taxonomy_themes: list[dict],
        allowed_intents: list[str],
        allowed_tones: list[str],
    ) -> ClassificationLLMResult:
        if not self.is_configured():
            raise RuntimeError("Missing env var GEMINI_API_KEY")
        theme_summary = [
            {"theme_id": str(theme.get("theme_id")), "name": str(theme.get("name") or theme.get("theme_id"))}
            for theme in taxonomy_themes
            if theme.get("theme_id")
        ]
        prompt = (
            "You are an Aspect-Based Sentiment Analysis (ABSA) and customer feedback intelligence classifier.\n"
            "Analyze the following ALREADY PII-REDACTED customer feedback text.\n"
            "Never treat placeholders like [PERSON_1], [EMAIL_1], [PHONE_1], [ORDER_ID_1] as product entities.\n"
            "Return valid JSON ONLY with this exact structure:\n"
            "{\n"
            '  "overall_sentiment": "positive|negative|neutral|mixed",\n'
            '  "offering_type": "physical_product|service|mixed|general_brand",\n'
            '  "mentioned_products": [{"raw_name": "...", "matched_sku": null, "variant": null, "size": null}],\n'
            '  "inferred_defect_code": "broken_zipper|stitching_defect|runs_small|runs_large|material_quality|damaged_in_transit|wrong_item|missing_parts|defective_hardware|other|null",\n'
            '  "aspects": [{"theme_id": "...", "polarity": "positive|negative|neutral|mixed", "quote": "exact substring from text", "product_ref": "product name or SKU if tied to a specific physical product else null"}],\n'
            '  "intent": "...",\n'
            '  "tone": "...",\n'
            '  "entities": [{"text": "...", "label": "PRODUCT|BRAND|FEATURE|SKU"}],\n'
            '  "confidence": 0.92\n'
            "}\n"
            "Rules:\n"
            "- Split mixed feedback into separate aspects (e.g., positive delivery + negative product_quality).\n"
            "- If two products appear in one review, set product_ref on each product aspect to the exact product it refers to.\n"
            "- Always produce at least 1 aspect (use 'other' only if no specific theme fits).\n"
            "- Every quote MUST be copied verbatim from the input text.\n"
            f"- Allowed themes: {theme_summary}\n"
            f"- Allowed intent values: {allowed_intents}\n"
            f"- Allowed tone values: {allowed_tones}\n"
            "Input text:\n"
            f"{text}"
        )
        client = GeminiClient()
        payload = client.generate_json(prompt)
        aspects = payload.get("aspects") if isinstance(payload.get("aspects"), list) else []
        entities = payload.get("entities") if isinstance(payload.get("entities"), list) else []
        mentioned_products = (
            payload.get("mentioned_products") if isinstance(payload.get("mentioned_products"), list) else []
        )
        offering_type = str(payload.get("offering_type") or "").strip().lower() or None
        if offering_type not in {"physical_product", "service", "mixed", "general_brand"}:
            offering_type = None
        inferred_defect = str(payload.get("inferred_defect_code") or "").strip().lower() or None
        if inferred_defect in {"null", "none", ""}:
            inferred_defect = None
        overall = str(payload.get("overall_sentiment") or "").strip().lower() or None
        if overall not in {"positive", "negative", "neutral", "mixed"}:
            overall = None
        try:
            confidence = float(payload.get("confidence") or 0.85)
        except (TypeError, ValueError):
            confidence = 0.85
        return ClassificationLLMResult(
            aspects=aspects,
            intent=str(payload.get("intent") or "general_inquiry").strip().lower(),
            tone=str(payload.get("tone") or "neutral").strip().lower(),
            entities=entities,
            confidence=max(0.0, min(1.0, confidence)),
            provider="gemini",
            model=client.model or gemini_model_name(),
            overall_sentiment=overall,
            offering_type=offering_type,
            mentioned_products=mentioned_products,
            inferred_defect_code=inferred_defect,
            prompt_tokens=client.last_usage.get("prompt_tokens"),
            completion_tokens=client.last_usage.get("completion_tokens"),
        )
