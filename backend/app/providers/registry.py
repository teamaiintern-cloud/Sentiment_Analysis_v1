"""Select translator and transcriber implementations from environment variables."""

from __future__ import annotations

import os

from app.core.config import get_settings
from app.providers.base import ClassifierLLM, Transcriber, Translator
from app.providers.gemini.classifier import GeminiClassifier
from app.providers.gemini.transcriber import GeminiTranscriber
from app.providers.gemini.translator import GeminiTranslator
from app.providers.groq.transcriber import GroqTranscriber, groq_key_diagnostics
from app.providers.openai.classifier import OpenAIClassifier
from app.providers.openai.transcriber import OpenAITranscriber, whisper_key_diagnostics
from app.providers.openai.translator import OpenAITranslator


def _provider_name(env_name: str, default: str) -> str:
    value = (os.environ.get(env_name) or "").strip().lower()
    if value:
        return value
    settings = get_settings()
    if env_name == "TRANSLATION_PROVIDER":
        return (settings.translation_provider or default).strip().lower()
    return (settings.transcription_provider or default).strip().lower()


def get_translator() -> Translator:
    name = _provider_name("TRANSLATION_PROVIDER", "gemini")
    if name == "gemini":
        return GeminiTranslator()
    if name == "openai":
        return OpenAITranslator()
    raise RuntimeError(f"Unsupported TRANSLATION_PROVIDER: {name}")


def get_classifier_llm() -> ClassifierLLM:
    name = (os.environ.get("LLM_PROVIDER") or "").strip().lower()
    if not name:
        name = (get_settings().llm_provider or "gemini").strip().lower()
    if name == "gemini":
        return GeminiClassifier()
    if name == "openai":
        return OpenAIClassifier()
    raise RuntimeError(f"Unsupported LLM_PROVIDER: {name}")


def transcription_provider_name() -> str:
    return _provider_name("TRANSCRIPTION_PROVIDER", "groq")


def get_transcriber() -> Transcriber:
    name = transcription_provider_name()
    if name == "groq":
        return GroqTranscriber()
    if name == "gemini":
        return GeminiTranscriber()
    if name == "openai":
        return OpenAITranscriber()
    raise RuntimeError(f"Unsupported TRANSCRIPTION_PROVIDER: {name}")


def transcription_diagnostics() -> dict:
    name = transcription_provider_name()
    if name == "groq":
        return groq_key_diagnostics()
    if name == "openai":
        return whisper_key_diagnostics()
    if name == "gemini":
        settings = get_settings()
        key_loaded = bool((settings.gemini_api_key or "").strip())
        return {
            "provider": "gemini",
            "model": settings.gemini_model,
            "key_loaded": key_loaded,
            "key_length": len(settings.gemini_api_key or ""),
            "key_source": "GEMINI_API_KEY (.env / os.environ)" if key_loaded else "unset",
        }
    return {
        "provider": name,
        "model": None,
        "key_loaded": False,
        "key_length": 0,
        "key_source": "unsupported",
    }
