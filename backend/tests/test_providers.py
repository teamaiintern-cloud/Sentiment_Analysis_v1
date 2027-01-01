import pytest

from app.providers.gemini.classifier import GeminiClassifier
from app.providers.gemini.client import GeminiClient, MissingGeminiKey
from app.providers.gemini.translator import GeminiTranslator
from app.providers.openai.classifier import OpenAIClassifier
from app.providers.openai.translator import OpenAITranslator
from app.providers.registry import get_classifier_llm, get_translator


def test_translator_and_classifier_selection_gemini(monkeypatch):
    monkeypatch.setenv("TRANSLATION_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    assert isinstance(get_translator(), GeminiTranslator)
    assert isinstance(get_classifier_llm(), GeminiClassifier)


def test_openai_stub_does_not_break_gemini_mode(monkeypatch):
    monkeypatch.setenv("TRANSLATION_PROVIDER", "gemini")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert isinstance(get_translator(), GeminiTranslator)
    stub = OpenAITranslator()
    with pytest.raises(RuntimeError, match="not configured"):
        stub.translate("hola", "es", "en")
    clf = OpenAIClassifier()
    assert not clf.is_configured()


def test_missing_gemini_api_key_gives_clear_error(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(
        "app.providers.gemini.client.get_settings",
        lambda: type("S", (), {"gemini_api_key": "", "gemini_model": "gemini-3.5-flash-lite"})(),
    )
    with pytest.raises(MissingGeminiKey, match="GEMINI_API_KEY"):
        GeminiClient()
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        GeminiTranslator()
