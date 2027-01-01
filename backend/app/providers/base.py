"""Provider interfaces used by translation and classification services."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class TranslationResult:
    translated_text: str
    source_lang: str
    target_lang: str
    provider: str
    model: str
    engine_ver: str


@dataclass
class TranscriptSegment:
    text: str
    start_ms: int | None = None
    end_ms: int | None = None


@dataclass
class TranscriptionResult:
    text: str
    language: str | None
    provider: str
    model: str
    status: str
    segments: list[TranscriptSegment] = field(default_factory=list)


class Translator(ABC):
    @abstractmethod
    def translate(self, text: str, source_lang: str, target_lang: str = "en") -> TranslationResult:
        raise NotImplementedError


@dataclass
class ClassificationLLMResult:
    aspects: list[dict]
    intent: str
    tone: str
    entities: list[dict]
    confidence: float
    provider: str
    model: str
    overall_sentiment: str | None = None
    offering_type: str | None = None
    mentioned_products: list[dict] = field(default_factory=list)
    inferred_defect_code: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    cost_usd: float | None = None


class ClassifierLLM(ABC):
    @abstractmethod
    def classify_feedback(
        self,
        text: str,
        taxonomy_themes: list[dict],
        allowed_intents: list[str],
        allowed_tones: list[str],
    ) -> ClassificationLLMResult:
        raise NotImplementedError

    @abstractmethod
    def is_configured(self) -> bool:
        raise NotImplementedError


class Transcriber(ABC):
    @abstractmethod
    def transcribe(
        self,
        audio_bytes: bytes,
        mime_type: str,
        language_hint: str | None = None,
    ) -> TranscriptionResult:
        raise NotImplementedError
