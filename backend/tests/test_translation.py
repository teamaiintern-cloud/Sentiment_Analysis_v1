import io

from sqlalchemy import select

from app.features.pii_redaction.engine import redact_text
from app.features.translation.language import detect_language
from app.features.translation.service import translate_redacted_text
from app.models import FeedbackItem, FeedbackTranslation
from app.providers.base import TranslationResult, Translator


SPANISH = "La entrega de Ali al 0300-5551234 fue rápida, pero la cremallera se rompió."
FRENCH = "La livraison du colis etait rapide et le service client a repondu."
ROMAN_URDU = "Delivery bohat late thi aur jacket ka zipper toot gaya."


class RecordingTranslator(Translator):
    def __init__(self):
        self.calls = []

    def translate(self, text, source_lang, target_lang="en"):
        self.calls.append(text)
        return TranslationResult(
            translated_text=f"Translated: {text}",
            source_lang=source_lang,
            target_lang=target_lang,
            provider="gemini",
            model="gemini-3.5-flash-lite",
            engine_ver="gemini-3.5-flash-lite",
        )


def test_langdetect_is_deterministic_across_languages():
    assert detect_language("Great service!").lang == "en"
    assert detect_language("Fast delivery").lang == "en"
    assert detect_language("The jacket is great").lang == "en"
    assert detect_language("Delivery was late, please refund my order.").lang == "en"
    assert detect_language(SPANISH).lang == "es"
    assert detect_language(FRENCH).lang == "fr"
    assert detect_language("Die Lieferung war schnell, aber der Reißverschluss ist kaputt.").lang == "de"
    assert detect_language(ROMAN_URDU).lang == "ur-latn"
    assert detect_language("ڈیلیوری بہت دیر سے آئی اور پیکج خراب تھا").lang == "ur"
    assert detect_language("التوصيل كان سريعا جدا لكن المنتج تالف").lang == "ar"


def test_english_import_strictly_bypasses_translation(client, db, tenant, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("Translation provider MUST NOT be called for English text")

    monkeypatch.setattr("app.providers.gemini.translator.GeminiTranslator.translate", boom)

    payload = {
        "items": [
            {
                "external_id": "en-bypass-1",
                "text": "Fast delivery from Ali (0300-5551234), but the jacket zip broke on day one.",
            }
        ]
    }
    response = client.post("/v1/feedback/imports", json=payload)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted"] == 1
    item = body["items"][0]
    assert item["detected_language"] == "en"
    assert item["lang"] == "en"
    assert item["was_translated"] is False
    assert item["is_translated"] is False
    assert item["translated_text"] is None
    assert "Ali" not in item["redacted_original"]
    assert "0300-5551234" not in item["redacted_original"]

    stored = db.scalar(
        select(FeedbackItem).where(
            FeedbackItem.external_id == "en-bypass-1",
            FeedbackItem.project_id == tenant["project_id"],
        )
    )
    assert stored is not None
    # Strictly no dummy translation row persisted for English
    translation = db.scalar(select(FeedbackTranslation).where(FeedbackTranslation.feedback_id == stored.id))
    assert translation is None


def test_english_translate_endpoint_returns_not_translated(client, monkeypatch):
    def boom(*_args, **_kwargs):
        raise AssertionError("Translation provider MUST NOT be called for English text")

    monkeypatch.setattr("app.providers.gemini.translator.GeminiTranslator.translate", boom)
    res = client.post("/v1/translation/translate", json={"text": "Fast delivery and great packaging!"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["detected_language"] == "en"
    assert body["is_translated"] is False
    assert body["translated_text"] is None
    assert body["original_text"] == "Fast delivery and great packaging!"


def test_spanish_import_returns_both_original_and_translated_text(client, db, tenant):
    response = client.post("/v1/feedback/imports", json={"text": SPANISH, "external_id": "es-1"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["accepted"] == 1
    item = body["items"][0]
    assert item["detected_language"] == "es"
    assert item["was_translated"] is True
    assert item["is_translated"] is True
    assert "Ali" not in item["redacted_original"]
    assert "0300-5551234" not in item["redacted_original"]
    assert "[PERSON_1]" in item["redacted_original"]
    assert "[PHONE_1]" in item["redacted_original"]
    assert item["translated_text"]
    assert "[PERSON_1]" in item["translated_text"]
    assert "[PHONE_1]" in item["translated_text"]

    stored = db.scalar(
        select(FeedbackItem).where(
            FeedbackItem.external_id == "es-1",
            FeedbackItem.project_id == tenant["project_id"],
        )
    )
    translation = db.scalar(select(FeedbackTranslation).where(FeedbackTranslation.feedback_id == stored.id))
    assert translation is not None
    assert translation.target_lang == "en"
    assert translation.source_lang == "es"
    assert translation.translated_text == item["translated_text"]


def test_placeholders_survive_translation(db, tenant):
    redacted = redact_text(SPANISH).redacted_text
    translator = RecordingTranslator()
    outcome = translate_redacted_text(
        db,
        workspace_id=tenant["workspace_id"],
        project_id=tenant["project_id"],
        redacted_text=redacted,
        translator=translator,
        source_lang="es",
    )
    assert translator.calls
    assert "Ali" not in translator.calls[0]
    assert "0300-5551234" not in translator.calls[0]
    assert "QZXQ0QZXQ" in translator.calls[0]
    assert outcome.is_translated is True
    assert outcome.translated_text
    assert "[PERSON_1]" in outcome.translated_text
    assert "[PHONE_1]" in outcome.translated_text


def test_french_and_roman_urdu_translate_and_complete(client):
    for ext, txt, expected_lang in [("fr-1", FRENCH, "fr"), ("ur-1", ROMAN_URDU, "ur-latn")]:
        response = client.post("/v1/feedback/imports", json={"text": txt, "external_id": ext})
        assert response.status_code == 200, response.text
        item = response.json()["items"][0]
        assert item["detected_language"] == expected_lang
        assert item["was_translated"] is True
        assert item["translated_text"]
        assert item["analysis_status"] == "COMPLETED"
        # Non-English translated items escalate to LLM_API cleanly
        assert item["analysis_tier"] == "LLM_API"
