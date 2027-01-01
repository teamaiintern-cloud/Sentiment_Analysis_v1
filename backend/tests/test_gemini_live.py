import os

import pytest

from app.features.sentiment.taxonomy import DEFAULT_THEMES
from app.models.schemas import INTENTS, TONES
from app.providers.gemini.classifier import GeminiClassifier
from app.providers.gemini.translator import GeminiTranslator


@pytest.mark.live_gemini
@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="GEMINI_API_KEY is not set")
def test_live_gemini_translates_redacted_spanish():
    translator = GeminiTranslator()
    result = translator.translate(
        "La entrega de [PERSON_1] al [PHONE_1] fue rápida.",
        "es",
        "en",
    )
    assert result.translated_text
    assert "[PERSON_1]" in result.translated_text
    assert "[PHONE_1]" in result.translated_text
    assert result.provider == "gemini"


@pytest.mark.live_gemini
@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="GEMINI_API_KEY is not set")
def test_live_gemini_classifies_mixed_review():
    clf = GeminiClassifier()
    res = clf.classify_feedback(
        "Fast delivery, but the jacket zipper broke on day one.",
        DEFAULT_THEMES,
        sorted(INTENTS),
        sorted(TONES),
    )
    assert res.provider == "gemini"
    assert res.overall_sentiment in {"mixed", "negative"}
    themes = {a["theme_id"]: a["polarity"] for a in res.aspects}
    assert "delivery" in themes
    assert "product_quality" in themes
    assert themes["delivery"] == "positive"
    assert themes["product_quality"] == "negative"
    assert res.intent in INTENTS
    assert res.tone in TONES
